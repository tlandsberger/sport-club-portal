"""Tarif und SEPA-Mandat einer Person:

- Abschnitt „Tarif und SEPA-Mandat“ der Personenseite (``people.services.register_person_section``): Vereinsleiter
  und -administratoren sehen im Verein alle Tarife und das Mandat maskiert; nur Vereinsleiter ändern den Tarif, sehen
  über „IBAN anzeigen“ (POST, protokolliert) die volle IBAN und erfassen Mandate von Papier. Abteilungsleitung und
  -administration sehen den Tarif der Abteilungsmitgliedschaft ihrer Abteilungen, keine Bankdaten.
- Abschnitt „Bankverbindung“ unter „Meine Daten“ (``register_my_data_section``) und „Bankverbindung ändern“: wer für
  die Person handelt (``rights.acts_for``); Minderjährige sehen ihre Bankverbindung nur maskiert.
- Reiter „SEPA“: neue Bankverbindungen zur Kenntnis nehmen, Export (nur Vereinsleiter).

Außerhalb der Sicht 404, sichtbar ohne Recht 403.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.core import areas, crypto
from portal.people import rights as people_rights
from portal.people import services as people_services
from portal.people.models import ClubMembership, DepartmentMembership, Person

from . import export, mandates, rights, services, tariffs
from .apply_forms import MandateForm
from .mandate_forms import ExportForm, PaperMandateForm
from .mandates_validation import BANK_UNREADABLE, format_iban
from .models import Mandate, MembershipSettings, Tariff

REFERENCE_ON_SAVE = "wird beim Speichern vergeben"


def _current(queryset: Any, today: date) -> Any:
    return queryset.filter(Q(left_on__isnull=True) | Q(left_on__gte=today))


def _detail_url(request: HttpRequest, person: Person) -> str:
    return reverse("people:detail", args=[person.pk]) + areas.origin_query(request) + "#tarif-mandat"


def _mandate_view(mandate: Mandate | None) -> dict[str, Any] | None:
    if mandate is None:
        return None
    return {"mandate": mandate, "masked": mandates.masked(mandate), "holder": mandates.holder(mandate)}


# Personenseite


def person_section(request: HttpRequest, person: Person) -> str | None:
    """Abschnitt „Tarif und SEPA-Mandat“ der Personenseite (die Sicht auf die Person prüft ``people``)."""
    user = request.user
    area = areas.current_area(request)
    today = timezone.localdate()
    manager = area.kind != "department" and people_rights.is_club_manager(user)
    club = ClubMembership.objects.filter(person=person).first()
    periods = list(
        _current(DepartmentMembership.objects.filter(person=person), today)
        .select_related("department")
        .order_by("department__position", "department__name")
    )
    if manager:
        show_club = club is not None and (club.left_on is None or club.left_on >= today)
    else:
        allowed = set(people_rights.managed_departments(user).values_list("pk", flat=True))
        if area.department is not None:
            allowed &= {area.department.pk}
        periods = [period for period in periods if period.department_id in allowed]
        show_club = False
    mandate = None
    if manager:
        mandate = mandates.active_of(person) or Mandate.objects.filter(person=person).order_by("-pk").first()
    if not show_club and not periods and mandate is None:
        return None
    head = manager and rights.is_head(user)
    assigned = {item.department_id: item for item in person.tariff_assignments.select_related("tariff")}
    age_mode = MembershipSettings.load().age_mode
    age = tariffs.age_for_tariffs(person, today, age_mode=age_mode)
    choices: dict[int | None, list[Tariff]] = {}
    if head:
        for tariff in Tariff.objects.all():
            choices.setdefault(tariff.department_id, []).append(tariff)
    memberships: list[tuple[str, Department | None]] = [("Verein", None)] if show_club else []
    memberships += [(period.department.name, period.department) for period in periods]
    rows = []
    for label, department in memberships:
        key = department.pk if department is not None else None
        found = assigned.get(key)
        current_id = found.tariff_id if found is not None else None
        rows.append(
            {
                "label": label,
                "department": department,
                "assignment": found,
                "review": found is not None and age is not None and not found.tariff.fits_age(age),
                "choices": [t for t in choices.get(key, []) if t.is_active or t.pk == current_id],
            }
        )
    context = {
        "person": person,
        "rows": rows,
        "manager": manager,
        "head": head,
        "bank": _mandate_view(mandate),
        "origin": areas.origin_query(request),
    }
    return render_to_string("membership/_person_section.html", context, request)


def _person_for_head(request: HttpRequest, person_pk: int) -> Person:
    """Person für Änderungen der Vereinsleitung: nicht sichtbar 404, sichtbar ohne Recht 403."""
    person = get_object_or_404(Person, pk=person_pk)
    if not people_rights.can_view_person(request.user, person):
        raise Http404
    if not rights.is_head(request.user):
        raise PermissionDenied
    return person


@login_required
@require_POST
def person_tariff(request: HttpRequest, person_pk: int) -> HttpResponse:
    """Tarif einer laufenden Mitgliedschaft ändern (nur Vereinsleiter); ``department`` leer: Vereinsmitgliedschaft."""
    person = _person_for_head(request, person_pk)
    today = timezone.localdate()
    raw_department, raw_tariff = request.POST.get("department", ""), request.POST.get("tariff", "")
    if (raw_department and not raw_department.isdigit()) or not raw_tariff.isdigit():
        return HttpResponseBadRequest("Ungültige Angaben.")
    department = get_object_or_404(Department, pk=int(raw_department)) if raw_department else None
    if department is None:
        member = _current(ClubMembership.objects.filter(person=person), today).exists()
    else:
        member = _current(DepartmentMembership.objects.filter(person=person, department=department), today).exists()
    tariff = Tariff.objects.filter(pk=int(raw_tariff)).first()
    current = tariffs.assigned(person, department)
    if not member or tariff is None or (not tariff.is_active and (current is None or current.tariff_id != tariff.pk)):
        return HttpResponseBadRequest("Diesen Tarif kannst du hier nicht wählen.")
    try:
        tariffs.assign(person, department, tariff, by=request.user)
    except ValidationError as problem:
        return HttpResponseBadRequest(" ".join(problem.messages))
    where = "Verein" if department is None else department.name
    messages.success(request, f"Tarif von {person.display_name} ({where}): {tariff.name}.")
    return redirect(_detail_url(request, person))


def _mandate_for_head(request: HttpRequest, pk: int) -> Mandate:
    """Mandat für die Vereinsleitung: andere als Vereinsleiter und -administratoren 404, Administratoren 403."""
    if not rights.can_view_requests(request.user):
        raise Http404
    if not rights.is_head(request.user):
        raise PermissionDenied
    return get_object_or_404(Mandate.objects.select_related("person"), pk=pk)


@login_required
@require_POST
def mandate_reveal(request: HttpRequest, pk: int) -> HttpResponse:
    """„IBAN anzeigen“: volle IBAN des Mandats (nur Vereinsleiter, protokolliert, nicht zwischengespeichert)."""
    mandate = _mandate_for_head(request, pk)
    try:
        iban = format_iban(mandates.reveal(mandate, by=request.user))
    except crypto.DecryptError:
        iban = ""
    context = {
        "mandate": mandate,
        "iban": iban,
        "unreadable": BANK_UNREADABLE,
        "holder": mandates.holder(mandate),
        "back": reverse("people:detail", args=[mandate.person_id]) + "?bereich=verein#tarif-mandat",
    }
    response = render(request, "membership/mandate_reveal.html", context)
    add_never_cache_headers(response)
    return response


@login_required
def mandate_paper(request: HttpRequest, person_pk: int) -> HttpResponse:
    """SEPA-Mandat von Papier erfassen (nur Vereinsleiter)."""
    if not rights.can_view_requests(request.user):
        raise Http404
    person = _person_for_head(request, person_pk)
    form = PaperMandateForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            found = mandates.record_paper(
                person, data["account_holder"], data["iban"], data["bic"], data["granted_on"], by=request.user
            )
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, f"SEPA-Mandat {found.reference} für {person.display_name} auf Papier erfasst.")
            return redirect(_detail_url(request, person))
    context = {
        "form": form,
        "person": person,
        "active": _mandate_view(mandates.active_of(person)),
        "back": reverse("people:detail", args=[person.pk]) + "?bereich=verein#tarif-mandat",
    }
    return render(request, "membership/mandate_paper.html", context)


# Meine Daten


def my_data_section(request: HttpRequest, person: Person) -> str | None:
    """Abschnitt „Bankverbindung“ unter „Meine Daten“: für Vereinsmitglieder bzw. Personen mit Mandat."""
    today = timezone.localdate()
    mandate = mandates.active_of(person)
    member = _current(ClubMembership.objects.filter(person=person), today).exists()
    if not member and mandate is None:
        return None
    context = {
        "person": person,
        "bank": _mandate_view(mandate),
        "allowed": member and rights.acts_for(request.user, person),
        "member": member,
        "own": person == people_rights.person_of(request.user),
    }
    return render_to_string("membership/_my_bank.html", context, request)


@login_required
def my_bank(request: HttpRequest, person_pk: int) -> HttpResponse:
    """„Bankverbindung ändern“: neues SEPA-Mandat für die eigene oder eine vertretene Person; das alte endet."""
    own = people_rights.person_of(request.user)
    if own is None:
        raise Http404
    person = next((item for item in people_services.family_of(own) if item.pk == person_pk), None)
    if person is None:
        raise Http404
    if not rights.acts_for(request.user, person) or not mandates.is_member(person):
        raise PermissionDenied
    back = reverse("people:my_data") + f"?person={person.pk}#bankverbindung"
    form = MandateForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if form.shown_hash() != services.mandate_text_hash():
            # Neu lesen und neu zustimmen; die Eingaben bleiben stehen.
            form = MandateForm(initial={**data, "agreed": False, "text_hash": services.mandate_text_hash()})
            errors = [services.MANDATE_TEXT_CHANGED]
        else:
            try:
                found = mandates.replace(person, data["account_holder"], data["iban"], data["bic"], by=request.user)
            except ValidationError as problem:
                errors = problem.messages
            else:
                messages.success(
                    request,
                    f"Bankverbindung gespeichert. Das neue SEPA-Mandat hat die Mandatsreferenz {found.reference}.",
                )
                return redirect(back)
    else:
        errors = []
    context = {
        "form": form,
        "errors": errors,
        "person": person,
        "own": person == own,
        "active": _mandate_view(mandates.active_of(person)),
        "mandate_text": services.mandate_text(reference=REFERENCE_ON_SAVE),
        "back": back,
    }
    return render(request, "membership/my_bank.html", context)


# Reiter „SEPA“


@login_required
@require_POST
def mandate_acknowledge(request: HttpRequest, pk: int) -> HttpResponse:
    mandate = _mandate_for_head(request, pk)
    mandates.acknowledge(mandate, by=request.user)
    messages.success(request, f"Neue Bankverbindung von {mandate.person.display_name} zur Kenntnis genommen.")
    return redirect(reverse("membership_sepa") + "#neue-bankverbindungen")


@login_required
@require_POST
def sepa_export(request: HttpRequest) -> HttpResponse:
    """Export als Excel (nur Vereinsleiter, protokolliert)."""
    if not rights.can_view_requests(request.user):
        raise Http404
    if not rights.is_head(request.user):
        raise PermissionDenied
    form = ExportForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Bitte gib einen gültigen Stichtag an.")
        return redirect(reverse("membership_sepa") + "#export")
    on = form.cleaned_data["on"]
    content = export.export_xlsx(on, only_mandate=form.cleaned_data["only_mandate"], by=request.user)
    response = HttpResponse(content, content_type=export.CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{export.filename(on)}"'
    add_never_cache_headers(response)
    return response


def sepa_context(can_edit: bool) -> dict[str, Any]:
    """Zusätzliches für den Reiter „SEPA“: neue Bankverbindungen (maskiert) und das Exportformular."""
    new = [
        {"mandate": mandate, "masked": mandates.masked(mandate)}
        for mandate in mandates.unacknowledged().select_related("person").order_by("created_at", "pk")
    ]
    return {"new_bank": new, "export_form": ExportForm() if can_edit else None}
