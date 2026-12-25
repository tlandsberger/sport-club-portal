"""Demo-Daten (``manage.py seed_demo``): nur bewusst, nur in ein leeres Portal, wiederholbar."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from portal.accounts import setup
from portal.accounts.models import User
from portal.accounts.services import is_set_up
from portal.billing import demo as billing_demo
from portal.billing import rates, services
from portal.billing.models import Claim, ClaimLine, ClaimStatus, HourlyRate
from portal.club.models import Club, Department
from portal.compliance.models import (
    ConsentRecord,
    Cycle,
    Declaration,
    Feature,
    Proof,
    ProofReview,
    ProofStatus,
    Template,
    TemplateVersion,
)
from portal.compliance.retention import add_months
from portal.core import areas
from portal.events import guests, participants
from portal.events.models import (
    Closure,
    Event,
    EventAttachment,
    EventFavorite,
    EventFunction,
    EventQuestion,
    EventType,
    GuestProfile,
    Occurrence,
    Participation,
    ParticipationStatus,
    ScheduleTrainer,
    TargetGroup,
)
from portal.notifications.models import SentNotification
from portal.people import rights
from portal.people.management.commands.seed_demo import DEMO_PASSWORD, PERSONS
from portal.people.models import (
    ClubMembership,
    DepartmentProfile,
    FieldDefinition,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)
from portal.privacy import demo as privacy_demo
from portal.privacy import holds, lifecycle
from portal.privacy.models import DeletionSchedule
from portal.shop import services as shop_services
from portal.shop import todo as shop_todo
from portal.shop.models import Order, OrderRound, Product, ShopSettings

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def mail_ready(db):
    """Mail-Versand eingerichtet (Voraussetzung für „Mitgliedsanträge annehmen“ in den Demodaten); verschickt wird in
    den Tests weiter in den Speicher."""
    from portal.club.models import MailSettings

    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "verein@example.org"
    cfg.save()


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    """Der Demo-Anhang landet nicht im echten Upload-Ordner."""
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def seed(**options) -> str:
    out = StringIO()
    call_command("seed_demo", stdout=out, **options)
    return out.getvalue()


def test_refuses_without_debug_or_force(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="PORTAL_DEBUG"):
        seed()
    assert not Person.objects.exists() and not Department.objects.exists()


def test_runs_with_debug(settings):
    settings.DEBUG = True
    assert "Demo-Daten angelegt" in seed()


def test_creates_club_departments_fields_and_persons(settings):
    settings.DEBUG = False
    seed(force=True)
    assert Club.load().name == "TSV Musterstadt"
    assert list(Department.objects.values_list("name", flat=True)) == ["Leichtathletik", "Turnen"]
    for department in Department.objects.all():
        assert FieldDefinition.objects.filter(department=department).count() == 2
    assert len(PERSONS) == 13
    assert Person.objects.count() == len(PERSONS) + 3  # dazu ein Gast und zwei Ausgetretene (privacy/demo.py)
    kinds = set(RoleAssignment.objects.values_list("kind", flat=True))
    assert kinds == {kind.value for kind in RoleKind}
    assert Representation.objects.count() == 2  # Petra vertritt Mia und Emil
    assert ClubMembership.objects.count() == 14  # alle außer dem Elternteil, dazu die zwei Ausgetretenen


def test_users_can_sign_in_with_the_demo_password(settings):
    seed(force=True)
    users = User.objects.all()
    assert users.count() == 10
    for user in users:
        assert user.check_password(DEMO_PASSWORD) and is_set_up(user)
        assert user.emailaddress_set.filter(verified=True, primary=True).exists()
    admin = User.objects.get(email="achim.albers@musterstadt.example")
    assert admin.is_staff and admin.is_superuser
    assert not User.objects.get(email="tom.tiedemann@musterstadt.example").is_staff


def test_rights_of_the_demo_persons(settings):
    seed(force=True)
    turnen_head = User.objects.get(email="tom.tiedemann@musterstadt.example")
    athlete = Person.objects.get(first_name="Ben")
    child = Person.objects.get(first_name="Mia")
    assert not rights.can_view_person(turnen_head, athlete)
    assert rights.can_view_person(turnen_head, child)
    parent = User.objects.get(email="petra.meyer@musterstadt.example")
    assert rights.can_edit_contact(parent, child)
    profile = DepartmentProfile.objects.get(person=child, department__name="Turnen")
    assert profile.values["riege"]


def test_creates_events_with_trainers_and_target_groups(settings):
    seed(force=True)
    assert EventType.objects.count() == 5  # je Abteilung Training und Kurs, beim Verein Fest
    assert EventFunction.objects.count() == 9
    assert EventFunction.objects.filter(is_billable=True).count() == 6
    assert list(Event.objects.values_list("title", flat=True)) == [
        "Kinderturnen",
        "Kreismeisterschaft",
        "Lauftraining",
        "Schnupperturnen",
        "Vereinsfest",
    ]
    assert ScheduleTrainer.objects.count() == 2
    for entry in ScheduleTrainer.objects.select_related("person__user"):
        assert is_set_up(entry.person.user)
    assert TargetGroup.objects.filter(max_age__isnull=False).count() == 1
    assert TargetGroup.objects.exclude(field_criteria={}).count() == 1
    assert Closure.objects.get().periods.count() == 1
    assert Occurrence.objects.filter(closure_period__isnull=False).exists()


def test_creates_upcoming_and_past_occurrences_with_registrations(settings):
    seed(force=True)
    now = timezone.now()
    for title in ("Kinderturnen", "Lauftraining", "Vereinsfest"):
        assert Occurrence.objects.filter(event__title=title, starts_at__gt=now, cancelled_at__isnull=True).exists()
    past = Occurrence.objects.filter(starts_at__lt=now)
    # zwei aktuelle der Leichtathletik, sechs in abgelaufenen Monaten, dazu Ottos Einsatz (privacy/demo.py)
    assert past.count() == 9
    assert Participation.objects.filter(occurrence__in=past, confirmed_at__isnull=False).count() == 7
    assert Participation.objects.filter(occurrence__in=past, confirmed_at__isnull=True).count() == 2
    assert EventQuestion.objects.count() == 1
    club = Participation.objects.filter(occurrence__event__title="Vereinsfest")
    assert club.filter(status=ParticipationStatus.REGISTERED).count() == 2
    assert club.get(status=ParticipationStatus.WAITLIST).person.first_name == "Lena"
    assert not EventFavorite.objects.exists()


def test_creates_one_external_event_with_registrations(settings):
    seed(force=True)
    event = Event.objects.select_related("department").exclude(host="").get()
    assert (event.title, event.department.name) == ("Kreismeisterschaft", "Leichtathletik")
    assert (event.host, event.host_url) == ("SV Nachbarstadt", "https://example.org/kreismeisterschaft")
    occurrence = event.occurrences.get()
    day = timezone.localdate(occurrence.starts_at)
    assert day == timezone.localdate() + timedelta(days=21)
    assert timezone.localdate(occurrence.registration_closes_at) == day - timedelta(days=7)
    registered = Participation.objects.filter(occurrence=occurrence, status=ParticipationStatus.REGISTERED)
    assert sorted(registered.values_list("person__first_name", flat=True)) == ["Anja", "Ben"]


def test_creates_guest_event_with_guest_and_public_attachment(settings, media):
    seed(force=True)
    assert Club.load().guest_privacy_text
    event = Event.objects.get(guests_welcome=True)
    assert (event.title, event.department.name) == ("Schnupperturnen", "Turnen")
    assert event.guest_token and not guests.signup_problem(event)
    profile = GuestProfile.objects.select_related("person").get()
    assert profile.home_club == "SV Nachbarstadt" and profile.confirmed_at is not None
    participation = Participation.objects.get(person=profile.person)
    assert participation.status == ParticipationStatus.REGISTERED
    assert participation.occurrence.event == event and participation.occurrence.starts_at > timezone.now()
    assert RoleAssignment.objects.get(person=profile.person).kind == RoleKind.GUEST
    paula = User.objects.get(email="paula.peters@musterstadt.example")
    assert participants.can_lead(paula, participation.occurrence)
    attachment = EventAttachment.objects.get()
    assert attachment.public and attachment.event == event
    content = (media / attachment.file.name).read_bytes()
    assert content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF")
    # Die Verweise der PDF-Datei zeigen auf die Querverweistabelle.
    assert content[int(content.split(b"startxref")[1].split()[0]) :].startswith(b"xref")


def test_demo_guest_gets_a_link_to_the_guest_page(settings, mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        seed(force=True)
    token = GuestProfile.objects.get().token
    mails = [mail for mail in mailoutbox if mail.to == ["jonas.jung@gast.example"]]
    assert mails and all(f"/gast/{token}/" in mail.body for mail in mails)


def test_creates_compliance_templates_and_answers(settings, media):
    seed(force=True)
    templates = {
        t.name: (t.department.name if t.department else None, t.kind, t.cycle, t.validity_months, t.four_eyes)
        for t in Template.objects.select_related("department")
    }
    assert templates == {
        "Ehrenkodex": (None, "declaration", Cycle.ONCE, None, False),
        "Erweitertes Führungszeugnis": (None, "proof", "", 60, True),
        "Erste-Hilfe-Kurs": ("Leichtathletik", "proof", "", 24, False),
        "Fotos und Veröffentlichung": (None, "consent", "", None, False),
    }
    assert Template.objects.get(feature=Feature.POLICE_CERTIFICATE).name == "Erweitertes Führungszeugnis"
    assert Template.objects.get(name="Erste-Hilfe-Kurs").allows_attachment
    assert set(TemplateVersion.objects.values_list("text", flat=True)) == {"Beispieltext – vom Verein zu ersetzen."}
    declaration = Declaration.objects.select_related("person").get()
    assert declaration.person.first_name == "Ulf"
    rows = {
        (row.person.first_name, row.version.template.name): row
        for row in Proof.objects.select_related("person", "version__template")
    }
    assert {key: row.status for key, row in rows.items()} == {
        ("Ulf", "Erweitertes Führungszeugnis"): ProofStatus.ACCEPTED,
        ("Ulf", "Erste-Hilfe-Kurs"): ProofStatus.SUBMITTED,
        ("Anja", "Erste-Hilfe-Kurs"): ProofStatus.ACCEPTED,
    }
    note = rows[("Ulf", "Erweitertes Führungszeugnis")]
    assert note.police_seen_on and not note.attachment
    assert sorted(review.reviewer_name for review in note.reviews.all()) == ["Lena Lorenz", "Vera Vogt"]
    pending = rows[("Ulf", "Erste-Hilfe-Kurs")]
    assert pending.filename == "erste-hilfe.pdf"
    assert (media / pending.attachment.name).read_bytes().startswith(b"%PDF-")
    assert RoleAssignment.objects.filter(person__first_name="Anja", kind=RoleKind.TRAINER).exists()


def test_creates_consents(settings):
    seed(force=True)
    photos = Template.objects.get(name="Fotos und Veröffentlichung")
    assert photos.audience == ["club_members", "guests"]
    assert photos.versions.get().text == "Beispieltext – vom Verein zu ersetzen."
    rows = ConsentRecord.objects.select_related("person").order_by("recorded_at", "pk")
    found: dict[str, list[ConsentRecord]] = {}
    for row in rows:
        found.setdefault(row.person.first_name, []).append(row)
    assert {name: [(r.channel, r.granted, r.withdrawal) for r in given] for name, given in found.items()} == {
        "Mia": [("portal", True, False)],
        "Ben": [("portal", True, False), ("portal", False, True)],
        "Karl": [("paper", True, False)],
        "Jonas": [("guest_page", True, False)],
    }
    assert found["Mia"][0].recorded_by_name == "Petra Meyer"
    (paper,) = found["Karl"]
    assert paper.recorded_by_name == "Vera Vogt"
    assert timezone.localdate(paper.recorded_at) == timezone.localdate() - timedelta(days=14)
    (guest,) = found["Jonas"]
    assert guest.guardian_name == "Julia Jung" and guest.recorded_by is None


def test_second_run_changes_nothing(settings):
    seed(force=True)

    def counts() -> list[int]:
        models = (
            Person,
            RoleAssignment,
            FieldDefinition,
            Event,
            Occurrence,
            Participation,
            Closure,
            TargetGroup,
            EventAttachment,
            HourlyRate,
            Claim,
            ClaimLine,
            Template,
            TemplateVersion,
            Declaration,
            Proof,
            ProofReview,
            ConsentRecord,
            DeletionSchedule,
            Product,
            OrderRound,
            Order,
        )
        return [model.objects.count() for model in models]

    before = counts()
    assert "schon angelegt" in seed(force=True)
    assert counts() == before


def test_keeps_the_set_up_admin(settings, rf):
    """Lässt den eingerichteten Vereinsadministrator (aus „Portal einrichten“) stehen."""
    from django.contrib.auth.models import AnonymousUser
    from django.contrib.sessions.middleware import SessionMiddleware
    from django.http import HttpResponse

    request = rf.post("/")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.user = AnonymousUser()
    assert setup.accept_code(request, setup.new_code())
    admin = setup.complete(
        request, club_name="Verein", club_short_name="V", first_name="Ada", last_name="Admin", email="admin@test.local"
    )
    admin.set_password("Sicher-12345!")
    admin.save()
    seed(force=True)
    assert Person.objects.count() == len(PERSONS) + 4  # dazu Gast, zwei Ausgetretene und der Administrator
    admin.refresh_from_db()
    assert admin.is_active and is_set_up(admin) and rights.is_club_admin(admin)


def test_refuses_portal_with_data(settings, person):
    with pytest.raises(CommandError, match="schon Daten"):
        seed(force=True)
    assert not Department.objects.exists()


def test_child_has_phone_number(settings):
    """Die Referenzbilder zeigen Mias Telefonnummer; sie steht schon in den Demo-Daten (unabhängig von den Specs)."""
    settings.DEBUG = True
    seed()
    assert Person.objects.get(first_name="Mia", last_name="Meyer").phone == "0170 1234567"


def test_creates_rates_for_the_demo_trainers_before_their_first_occurrence(settings):
    seed(force=True)
    trainers = {
        (rate.person.first_name, rate.function.department.name, rate.function.name): rate.amount
        for rate in HourlyRate.objects.select_related("person", "function__department")
    }
    assert trainers == {
        ("Ulf", "Leichtathletik", "Trainer"): Decimal("15.00"),
        ("Ulf", "Leichtathletik", "Co-Trainer"): Decimal("10.00"),
        ("Paula", "Turnen", "Trainer"): Decimal("15.00"),
        ("Paula", "Turnen", "Co-Trainer"): Decimal("10.00"),
        ("Otto", "Turnen", "Trainer"): Decimal("15.00"),  # privacy/demo.py
    }
    # Jede abrechnungsrelevante Einteilung der Demo hat am Termintag einen Satz.
    rows = Participation.objects.filter(function__is_billable=True).select_related("occurrence")
    assert rows.exists()
    for row in rows:
        day = timezone.localdate(row.occurrence.starts_at)
        assert rates.rate_for(row.person_id, row.function_id, day) is not None


def test_creates_an_approved_and_a_submitted_claim_and_open_hours(settings):
    seed(force=True)
    club = Club.load()
    assert (club.billing_deadline_day, club.billing_deadline_months) == (5, 3)
    assert club.tax_free_allowance == Decimal("3000.00")
    current = timezone.localdate().replace(day=1)
    previous = billing_demo.month_before(current)
    own = Claim.objects.exclude(person__first_name="Otto").order_by("month")  # Otto: privacy/demo.py
    claims = [(c.person.first_name, c.month, c.status, c.total_amount) for c in own]
    assert claims == [
        ("Ulf", billing_demo.month_before(previous), ClaimStatus.APPROVED, Decimal("45.00")),
        ("Ulf", previous, ClaimStatus.SUBMITTED, Decimal("45.00")),
    ]
    assert ClaimLine.objects.filter(claim__in=own).count() == 4
    ulf = Person.objects.get(first_name="Ulf")
    opened = [view for view in services.months_for(ulf) if view.claim is None]
    assert any(view.month == current and view.lines for view in opened)
    paula = Person.objects.get(first_name="Paula")
    (view,) = [view for view in services.months_for(paula) if view.month == previous]
    assert view.claim is None and len(view.lines) == 1 and len(view.unconfirmed) == 1


@pytest.mark.parametrize("day", ["2027-01-01", "2027-01-03", "2027-01-06", "2027-01-10", "2027-01-11", "2027-03-31"])
def test_claims_do_not_depend_on_the_day_of_the_month(settings, monkeypatch, day):
    """Immer Vorvormonat freigegeben und Vormonat eingereicht, nie verspätet; der offene Einsatz liegt im laufenden
    Monat."""
    moment = timezone.make_aware(datetime.fromisoformat(f"{day}T12:00"))
    monkeypatch.setattr(timezone, "now", lambda: moment)
    seed(force=True)
    current = timezone.localdate().replace(day=1)
    previous = billing_demo.month_before(current)
    own = Claim.objects.exclude(person__first_name="Otto").order_by("month")  # Otto: privacy/demo.py
    assert [(c.month, c.status, c.is_late, c.lines.count()) for c in own] == [
        (billing_demo.month_before(previous), ClaimStatus.APPROVED, False, 2),
        (previous, ClaimStatus.SUBMITTED, False, 2),
    ]
    ulf = Participation.objects.filter(person__first_name="Ulf", occurrence__starts_at__lte=moment)
    (unconfirmed,) = ulf.filter(confirmed_at__isnull=True)
    assert timezone.localdate(unconfirmed.occurrence.starts_at).replace(day=1) == current


def test_schedules_two_departed_persons_without_deleting_or_mailing(
    settings, mailoutbox, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        seed(force=True)
    today = timezone.localdate()
    schedules = {item.person.first_name: item for item in DeletionSchedule.objects.select_related("person")}
    assert set(schedules) == {"Doris", "Otto"}
    for item in schedules.values():
        assert item.notice_sent_at is not None and item.unbound_since == add_months(today, -1)
        assert item.due_on == add_months(item.unbound_since, 3) > today
        assert not User.objects.filter(person=item.person).exists()
    held = holds.holds([item.person_id for item in schedules.values()], today)
    assert set(held) == {schedules["Otto"].person_id}
    claim = Claim.objects.get(person__first_name="Otto")
    assert claim.status == ClaimStatus.SUBMITTED and claim.lines.count() == 1
    assert claim.total_amount == claim.lines.get().amount == Decimal("15.00")
    addresses = {item.person.email for item in schedules.values()}
    assert not [mail for mail in mailoutbox if addresses & set(mail.to)]
    # Der Tagesjob lässt die Vormerkungen, wie sie sind.
    before = list(DeletionSchedule.objects.values_list("pk", "due_on", "notice_sent_at"))
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        lifecycle.refresh()
    assert not callbacks
    assert list(DeletionSchedule.objects.values_list("pk", "due_on", "notice_sent_at")) == before


def test_privacy_demo_is_idempotent(settings):
    seed(force=True)
    departments = {item.name: item for item in Department.objects.all()}
    persons = {item.first_name: item for item in Person.objects.all()}
    counts = (Person.objects.count(), DeletionSchedule.objects.count(), Claim.objects.count())
    privacy_demo.create(departments, persons)
    assert (Person.objects.count(), DeletionSchedule.objects.count(), Claim.objects.count()) == counts


def test_creates_shop_products_rounds_and_orders(settings):
    seed(force=True)
    products = {item.name: item for item in Product.objects.select_related("department")}
    assert set(products) == {"Trainingsanzug", "T-Shirt", "Vereinsschal"}
    assert products["Vereinsschal"].department is None
    assert not products["Trainingsanzug"].single_order_allowed
    shirt = products["T-Shirt"]
    assert shirt.single_order_allowed and shirt.shipping_cost == Decimal("4.90") and shirt.note_label == "Namensdruck"
    assert {item.partner for item in products.values()} == {"Sporthaus Beispiel", "Textildruck Muster"}
    assert ShopSettings.objects.get(department__name="Leichtathletik").payment_info
    winter = OrderRound.objects.get(name="Winter")
    assert winter.is_open and timezone.localdate(winter.closes_at) == timezone.localdate() + timedelta(days=10)
    assert sorted((o.person.first_name, o.created_by.email.split(".")[0]) for o in winter.orders.all()) == [
        ("Emil", "petra"),
        ("Mia", "petra"),
    ]
    autumn = OrderRound.objects.get(name="Herbst")
    assert not autumn.is_open
    assert {o.person.first_name: shop_services.status(o) for o in autumn.orders.all()} == {
        "Ben": "zu bezahlen",
        "Emil": "bezahlt",
        "Anja": "ausgegeben",
    }
    assert Order.objects.get(round__isnull=True).address["street"]


def test_shop_demo_sends_nothing_and_leaves_nothing_to_do_for_the_management(
    settings, mailoutbox, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        seed(force=True)
    assert not SentNotification.objects.filter(kind="shop").exists()
    assert not [mail for mail in mailoutbox if "Bestell" in mail.subject + mail.body]
    for email in ("lena.lorenz", "achim.albers", "petra.meyer"):
        user = User.objects.get(email=f"{email}@musterstadt.example")
        viewer = areas.Viewer(user)
        assert not [item for item in shop_todo.todos(viewer)], email
