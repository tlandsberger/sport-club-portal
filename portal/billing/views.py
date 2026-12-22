"""Seiten „Stundensätze“ je Veranstalter (Spec 5.1) und „Meine Abrechnung“ (Spec 5.5). Rechte über ``rights``,
Änderungen über ``rates`` und ``services``."""

from __future__ import annotations

from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import dateformat
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.events import organizers, trainers
from portal.people import rights as people_rights
from portal.people.models import Person

from . import rates, rights, services
from .forms import RateForm
from .models import HourlyRate


def _organizer(request: HttpRequest, scope: str) -> Department | None:
    """Veranstalter der URL, wenn der Benutzer seine Sätze pflegt: 404 außerhalb der Sicht, 403 für Administratoren
    des Veranstalters (sie sehen ihn, pflegen aber keine Sätze)."""
    department = organizers.parse_scope(scope)
    if rights.can_manage_rates(request.user, department):
        return department
    if people_rights.can_manage_events(request.user, department):
        raise PermissionDenied
    raise Http404


def _int(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdigit() else None


@login_required
def rates_start(request: HttpRequest) -> HttpResponse:
    """Menüpunkt „Stundensätze“: zum ersten Veranstalter, dessen Sätze der Benutzer pflegt."""
    available = rights.rate_organizers(request.user)
    if not available:
        raise Http404
    return redirect("billing_rates", organizers.scope_of(available[0]))


@login_required
def rates_page(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    url = reverse("billing_rates", args=[scope])
    rows = rates.overview(request.user, department)
    editable = [row.person for row in rows if row.can_edit]
    functions = [item for item in rates.billable_functions(department) if item.is_active and item.is_billable]
    if request.method == "POST":
        form = RateForm(request.POST, persons=editable, functions=functions)
        if form.is_valid():
            data = form.cleaned_data
            try:
                rate = rates.add_rate(
                    data["person"], data["function"], data["valid_from"], data["amount"], request.user
                )
            except rates.BillingError as problem:
                form.add_error(None, str(problem))
            else:
                messages.success(
                    request,
                    f"Satz für {rate.person.display_name} als {rate.function} ab {rate.valid_from:%d.%m.%Y} angelegt.",
                )
                return redirect(url)
    else:
        selected = _int(request.GET.get("person", ""))
        form = RateForm(initial={"person": selected}, persons=editable, functions=functions)
    confirm = _int(request.GET.get("loeschen", ""))
    available = rights.rate_organizers(request.user)
    return render(
        request,
        "billing/rates.html",
        {
            "department": department,
            "scope": scope,
            "url": url,
            "rows": rows,
            "form": form,
            "has_functions": bool(functions),
            "can_add": bool(editable and functions),
            "confirm": confirm,
            "organizers": [(item, organizers.scope_of(item)) for item in available] if len(available) > 1 else [],
        },
    )


@login_required
@require_POST
def rate_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    """Satz löschen; ohne Bestätigung (ohne JavaScript) zurück zur Seite mit offener Rückfrage."""
    department = _organizer(request, scope)
    rate = get_object_or_404(
        HourlyRate.objects.select_related("person", "function__department"), pk=pk, function__department=department
    )
    url = reverse("billing_rates", args=[scope])
    if not request.POST.get("confirmed"):
        return redirect(f"{url}?loeschen={rate.pk}")
    try:
        rates.delete_rate(rate, request.user)
    except rates.BillingError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Satz für {rate.person.display_name} ab {rate.valid_from:%d.%m.%Y} gelöscht.")
    return redirect(url)


# Meine Abrechnung


@login_required
def my_claims(request: HttpRequest) -> HttpResponse:
    """„Meine Abrechnung“: oben „Noch bestätigen“, darunter je eigener und vertretener Person die Monate je
    Veranstalter mit Einreichen und (mit Freibetrag) der Jahressumme."""
    pending = trainers.open_confirmations(request.user)
    persons = services.my_claims(request.user)
    return render(
        request,
        "billing/my_claims.html",
        {
            "pending": [
                (row, trainers.default_minutes(row.occurrence), trainers.locked_reason(row)) for row in pending
            ],
            "persons": persons,
            "allowance": services.allowance(),
            "several": len({row.person_id for row in pending} | {entry.person.pk for entry in persons}) > 1,
        },
    )


def claim_organizer(scope: str) -> Department | None:
    """Veranstalter einer Abrechnung aus der URL bzw. dem Formular: ``verein`` oder die ID einer Abteilung, auch einer
    deaktivierten (Abrechnungen aus der Zeit davor); Unbekanntes → 404."""
    if scope == organizers.CLUB_SCOPE:
        return None
    if scope.isascii() and scope.isdigit():
        department = Department.objects.filter(pk=int(scope)).first()
        if department is not None:
            return department
    raise Http404


def _month_param(value: str) -> date:
    year, _, month = value.partition("-")
    if not (year.isascii() and year.isdigit() and month.isascii() and month.isdigit()):
        raise Http404
    try:
        return date(int(year), int(month), 1)
    except ValueError:
        raise Http404 from None


@login_required
@require_POST
def claim_submit(request: HttpRequest) -> HttpResponse:
    """Monat einreichen: die Person selbst oder ihr Vertreter. Leiter des Veranstalters sehen die Abrechnungen, reichen
    aber nicht ein (403, wenn sie die Person sehen); für alle anderen gibt es sie nicht (404)."""
    person = get_object_or_404(Person, pk=_int(request.POST.get("person", "")) or 0)
    department = claim_organizer(request.POST.get("scope", ""))
    month = _month_param(request.POST.get("monat", ""))
    if not rights.can_submit(request.user, person):
        if rights.can_review(request.user, department) and people_rights.can_view_person(request.user, person):
            raise PermissionDenied
        raise Http404
    try:
        services.submit(person, department, month, request.user)
    except services.BillingError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(
            request, f"Abrechnung für {dateformat.format(month, 'F Y')} von {person.display_name} eingereicht."
        )
    return redirect("my_claims")
