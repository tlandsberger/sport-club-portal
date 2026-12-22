"""Seite „Stundensätze“ je Veranstalter (Spec 5.1). Rechte über ``rights``, Änderungen über ``rates``."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.events import organizers
from portal.people import rights as people_rights

from . import rates, rights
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
