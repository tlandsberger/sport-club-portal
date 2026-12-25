"""Seiten zum Austritt: „Ich“ → „Mitgliedschaft“ (eigene und vertretene Personen, „Austritt erklären“ mit Vorschau)
und im Verein der Reiter „Austritte“ (sehen Vereinsleiter und -administratoren; zur Kenntnis nehmen, Datum ändern,
zurücknehmen und eintragen nur Vereinsleiter). Fachlogik in ``resignation``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.people import rights as people_rights
from portal.people import services as people
from portal.people.models import ClubMembership, DepartmentMembership, Person
from portal.people.services import MembershipError

from . import mandates, resignation, rights, services
from .models import Mandate, Resignation, Tariff, TariffAssignment
from .resignation_forms import EnterResignationForm, LeaveDateForm
from .views import _guard, _require_head

DONE_PER_PAGE = 50


def _fmt(day: Any) -> str:
    return day.strftime("%d.%m.%Y")


# „Ich“ → „Mitgliedschaft“


@dataclass
class FamilyEntry:
    person: Person
    allowed: bool
    club: ClubMembership | None
    departments: list[DepartmentMembership] = field(default_factory=list)
    # Tarif je Mitgliedschaft (``None``: Verein, sonst ID der Abteilung) und das laufende SEPA-Mandat, maskiert
    tariffs: dict[int | None, Tariff] = field(default_factory=dict)
    mandate: Mandate | None = None
    masked_iban: str = ""
    # Bankverbindung angeben: wer für die Person handelt, solange die Vereinsmitgliedschaft läuft
    bank_allowed: bool = False

    @property
    def club_tariff(self) -> Tariff | None:
        return self.tariffs.get(None)


def _family(request: HttpRequest) -> list[Person]:
    own = people_rights.person_of(request.user)
    if own is None:
        raise Http404
    return people.family_of(own)


@login_required
def my_membership(request: HttpRequest) -> HttpResponse:
    """Mitgliedschaften der eigenen und der vertretenen Personen; je laufender Mitgliedschaft „Austritt erklären“,
    wenn der Benutzer für die Person handeln darf. Dazu die eigenen Mitgliedsanträge und „Mitgliedschaft
    beantragen“, solange das Portal Anträge annimmt."""
    persons = _family(request)
    ids = [person.pk for person in persons]
    clubs = {row.person_id: row for row in ClubMembership.objects.filter(person_id__in=ids)}
    if not clubs and not rights.has_membership_page(request.user):
        raise Http404
    today = timezone.localdate()
    periods = (
        DepartmentMembership.objects.filter(person_id__in=ids)
        .exclude(left_on__lt=today)
        .select_related("department")
        .order_by("department__position", "department__name", "joined_on")
    )
    entries = [
        FamilyEntry(person, rights.acts_for(request.user, person), clubs.get(person.pk))
        for person in persons
        if person.pk in clubs
    ]
    by_person = {entry.person.pk: entry for entry in entries}
    for period in periods:
        if period.person_id in by_person:
            by_person[period.person_id].departments.append(period)
            period.tariff = None  # type: ignore[attr-defined]
    for item in TariffAssignment.objects.filter(person_id__in=list(by_person)).select_related("tariff"):
        by_person[item.person_id].tariffs[item.department_id] = item.tariff
    for entry in entries:
        for period in entry.departments:
            period.tariff = entry.tariffs.get(period.department_id)  # type: ignore[attr-defined]
    for entry in entries:
        club = entry.club
        entry.bank_allowed = entry.allowed and club is not None and (club.left_on is None or club.left_on >= today)
    for person_id, mandate in mandates.active_for(list(by_person)).items():
        by_person[person_id].mandate = mandate
        by_person[person_id].masked_iban = mandates.masked(mandate)
    own = people_rights.person_of(request.user)
    declared = set(
        Resignation.objects.filter(department_membership__in=periods, withdrawn_at__isnull=True).values_list(
            "department_membership_id", flat=True
        )
    )
    accepting = services.accepting()
    context = {
        "entries": entries,
        "own": own,
        "today": today,
        "declared": declared,
        "requests": list(services.requests_of(request.user)),
        "accepting": accepting,
        "can_apply": accepting
        and (bool(services.applicable_persons(request.user)) or services.can_apply_for_new(request.user)),
    }
    return render(request, "membership/my_membership.html", context)


def _target(request: HttpRequest, person_pk: int, department_pk: int | None) -> tuple[Person, Department | None]:
    """Person der Familie (sonst 404) und Abteilung, in der sie zurzeit Mitglied ist (sonst 404); 403 ohne Recht."""
    person = next((item for item in _family(request) if item.pk == person_pk), None)
    if person is None:
        raise Http404
    department = None
    if department_pk is not None:
        department = get_object_or_404(Department, pk=department_pk)
        today = timezone.localdate()
        current = DepartmentMembership.objects.filter(person=person, department=department).exclude(left_on__lt=today)
        if not current.exists():
            raise Http404
    elif not ClubMembership.objects.filter(person=person).exists():
        raise Http404
    if not rights.acts_for(request.user, person):
        raise PermissionDenied
    return person, department


@login_required
def my_resign(request: HttpRequest, person_pk: int, department_pk: int | None = None) -> HttpResponse:
    """„Austritt erklären“: Vorschau des Datums und Hinweistext der Kündigungsregeln; Absenden erklärt den Austritt
    sofort (ohne Freigabe)."""
    person, department = _target(request, person_pk, department_pk)
    if request.method == "POST":
        try:
            found = resignation.declare(person, department, by=request.user)
        except MembershipError as problem:
            messages.error(request, str(problem))
            return redirect("my_membership")
        where = "dem Verein" if department is None else department.name
        messages.success(
            request,
            f"Austritt erklärt: {person.display_name} tritt zum {_fmt(found.left_on)} aus {where} aus. "
            "Eine Eingangsbestätigung kommt per Mail.",
        )
        return redirect("my_membership")
    context: dict[str, Any] = {"person": person, "department": department, "problem": ""}
    try:
        context["left_on"] = resignation.preview(person, department)
    except MembershipError as problem:
        context["problem"] = str(problem)
    context["rule"] = resignation.notice_rule_for(department)
    if department is None and "left_on" in context:
        # Mit dem Verein enden nur Abteilungen, die sonst später (oder gar nicht) enden würden.
        later = Q(left_on__isnull=True) | Q(left_on__gt=context["left_on"])
        context["ending"] = [
            period.department
            for period in person.department_memberships.filter(later)
            .select_related("department")
            .order_by("department__position", "department__name")
        ]
    return render(request, "membership/resign.html", context)


# Verein → „Austritte“


@login_required
def resignations_page(request: HttpRequest) -> HttpResponse:
    """Reiter „Austritte“: neue (noch nicht zur Kenntnis genommen und nicht zurückgenommen) stehen vollständig oben,
    die übrigen seitenweise; feste Zahl Abfragen."""
    can_edit = _guard(request)
    found = Resignation.objects.select_related(
        "person__club_membership", "department", "department_membership", "declared_by__person"
    ).order_by("-created_at", "-pk")
    new = Q(acknowledged_at__isnull=True, withdrawn_at__isnull=True)
    page = Paginator(found.exclude(new), DONE_PER_PAGE).get_page(request.GET.get("seite"))
    rows = [*found.filter(new), *page.object_list]
    # Welcher Austritt gilt, hängt von allen Vereinsaustritten der gezeigten Personen ab, auch von anderen Seiten.
    siblings = found.filter(
        person_id__in=[row.person_id for row in rows], department__isnull=True, withdrawn_at__isnull=True
    )
    context = {
        "tab": "resignations",
        "can_edit": can_edit,
        "rows": rows,
        "page": page,
        "today": timezone.localdate(),
        "current": resignation.current_ids([*rows, *siblings]),
    }
    return render(request, "membership/resignations.html", context)


@login_required
def resignation_new(request: HttpRequest) -> HttpResponse:
    """„Austritt eintragen“ (z. B. schriftlich eingegangen): nur Vereinsleiter."""
    _require_head(request)
    form = EnterResignationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        person, department = form.cleaned_data["person"], form.cleaned_data["department"]
        try:
            found = resignation.declare(person, department, by=request.user, received=form.cleaned_data["received_on"])
        except MembershipError as problem:
            form.add_error(None, str(problem))
        else:
            where = "dem Verein" if department is None else department.name
            messages.success(
                request, f"Austritt eingetragen: {person.display_name} tritt zum {_fmt(found.left_on)} aus {where} aus."
            )
            return redirect("membership_resignations")
    return render(request, "membership/resignation_new.html", {"form": form})


def _resignation(request: HttpRequest, pk: int) -> Resignation:
    _require_head(request)
    return get_object_or_404(Resignation.objects.select_related("person", "department"), pk=pk)


@login_required
def resignation_date(request: HttpRequest, pk: int) -> HttpResponse:
    """Austrittsdatum ändern (nur Vereinsleiter)."""
    found = _resignation(request, pk)
    if not resignation.is_current(found):
        raise Http404
    form = LeaveDateForm(request.POST if request.method == "POST" else None, initial={"left_on": found.left_on})
    if request.method == "POST" and form.is_valid():
        try:
            resignation.change_date(found, form.cleaned_data["left_on"], by=request.user)
        except MembershipError as problem:
            form.add_error("left_on", str(problem))
        else:
            messages.success(request, f"Austrittsdatum von {found.person.display_name} geändert.")
            return redirect("membership_resignations")
    return render(request, "membership/resignation_date.html", {"form": form, "resignation": found})


@login_required
@require_POST
def resignation_acknowledge(request: HttpRequest, pk: int) -> HttpResponse:
    found = _resignation(request, pk)
    resignation.acknowledge(found, by=request.user)
    messages.success(request, f"Austritt von {found.person.display_name} zur Kenntnis genommen.")
    return redirect("membership_resignations")


@login_required
@require_POST
def resignation_withdraw(request: HttpRequest, pk: int) -> HttpResponse:
    found = _resignation(request, pk)
    try:
        resignation.withdraw(found, by=request.user)
    except MembershipError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Austritt von {found.person.display_name} zurückgenommen.")
    return redirect("membership_resignations")
