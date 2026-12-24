"""Seiten „Stundensätze“ je Veranstalter (Spec 5.1), „Meine Abrechnung“, „Abrechnungen“, Prüfansicht und Seite der
Abrechnung (Spec 5.3, 5.5). Rechte über ``rights``,
Änderungen über ``rates`` und ``services``."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import dateformat
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.core import areas
from portal.events import organizers, trainers
from portal.people import rights as people_rights
from portal.people.models import Person

from . import export, pdf, rates, review, rights, services
from .forms import RateForm, ReturnForm
from .models import Claim, ClaimStatus, HourlyRate


def _organizer(request: HttpRequest, scope: str) -> Department | None:
    """Veranstalter der URL, wenn der Benutzer seine Sätze pflegt: 404 außerhalb der Sicht, 403 für Administratoren
    des Veranstalters (sie sehen ihn, pflegen aber keine Sätze). Deaktivierte Abteilungen gibt es nur für
    Vereinsleiter (Nachträge, Ruling R16)."""
    department = claim_organizer(scope)
    if department is not None and not department.is_active and not people_rights.is_club_head(request.user):
        raise Http404
    if rights.can_manage_rates(request.user, department):
        return department
    if people_rights.can_manage_events(request.user, department):
        raise PermissionDenied
    raise Http404


def _int(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdigit() else None


@login_required
def rates_start(request: HttpRequest) -> HttpResponse:
    """Alte Adresse ohne Veranstalter: zum aktuellen bzw. ersten Bereich, dessen Sätze der Benutzer pflegt."""
    available = rights.rate_organizers(request.user)
    if not available:
        raise Http404
    return redirect("billing_rates", areas.first_scope(request, available))


def _organizer_filter(
    request: HttpRequest, scope: str, available: Callable[[Any], list[Department | None]]
) -> areas.DepartmentFilter | None:
    """Filter „Abteilung“ für Seiten je Veranstalter im Verein (``available(user)``: Veranstalter mit Recht)."""
    if areas.current_area(request).kind != "club":
        return None
    return areas.department_filter(request, available(request.user), current=scope)


@login_required
@areas.area_scoped
def rates_page(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    url = areas.area_url(request, "billing_rates", scope)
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
            "department_filter": _organizer_filter(request, scope, rights.rate_organizers),
        },
    )


@login_required
@require_POST
@areas.area_scoped
def rate_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    """Satz löschen; ohne Bestätigung (ohne JavaScript) zurück zur Seite mit offener Rückfrage."""
    department = _organizer(request, scope)
    rate = get_object_or_404(
        HourlyRate.objects.select_related("person", "function__department"), pk=pk, function__department=department
    )
    url = areas.area_url(request, "billing_rates", scope)
    if not request.POST.get("confirmed"):
        return redirect(areas.with_query(url, f"loeschen={rate.pk}"))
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
    reasons = trainers.locked_reasons(pending)
    return render(
        request,
        "billing/my_claims.html",
        {
            "pending": [
                (row, trainers.default_minutes(row.occurrence), reason)
                for row, reason in zip(pending, reasons, strict=True)
            ],
            "persons": persons,
            "confirm_withdraw": _int(request.GET.get("zurueckziehen", "")),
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


@login_required
@require_POST
def claim_withdraw(request: HttpRequest, pk: int) -> HttpResponse:
    """Zurückgegebene Abrechnung zurückziehen (Ruling R15): die Person selbst oder ihr Vertreter; ohne Bestätigung
    (ohne JavaScript) zurück zur Seite mit offener Rückfrage. Wer die Abrechnung sieht, ohne einzureichen (Leiter),
    bekommt 403, alle anderen 404."""
    claim = get_object_or_404(Claim.objects.select_related("person", "department"), pk=pk)
    if not rights.can_submit(request.user, claim.person):
        if rights.can_view_claim(request.user, claim):
            raise PermissionDenied
        raise Http404
    url = reverse("my_claims")
    if not request.POST.get("confirmed"):
        return redirect(f"{url}?zurueckziehen={claim.pk}")
    try:
        services.withdraw(claim, request.user)
    except services.BillingError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(
            request,
            f"Abrechnung für {dateformat.format(claim.month, 'F Y')} von {claim.person.display_name} zurückgezogen.",
        )
    return redirect(url)


# Abrechnungen prüfen, freigeben, zurückgeben


def _review_organizer(request: HttpRequest, scope: str) -> Department | None:
    """Veranstalter der URL, wenn der Benutzer seine Abrechnungen prüft (auch deaktivierte Abteilungen für
    Vereinsleiter); sonst 404 – Administratoren sehen Abrechnungen nicht."""
    department = claim_organizer(scope)
    if not rights.can_review(request.user, department):
        raise Http404
    return department


@login_required
def claims_start(request: HttpRequest) -> HttpResponse:
    """Alte Adresse ohne Veranstalter: zum aktuellen bzw. ersten Bereich, dessen Abrechnungen der Benutzer prüft."""
    available = rights.review_organizers(request.user)
    if not available:
        raise Http404
    return redirect("billing_claims", areas.first_scope(request, available))


@login_required
@areas.area_scoped(substitute=False)
def claims_page(request: HttpRequest, scope: str) -> HttpResponse:
    """„Abrechnungen“: Monate mit Zahl eingereicht, freigegeben, zurückgegeben und offen – in einer Abteilung ihre, im
    Verein die des Vereins und aller Abteilungen, deren Abrechnungen der Benutzer prüft, mit Filter „Abteilung“ und
    Etikett je Zeile (Spec 5.4)."""
    department = _review_organizer(request, scope)
    department_filter = None
    if scope == organizers.CLUB_SCOPE:
        department_filter = areas.department_filter(request, rights.review_organizers(request.user))
    shown = list(department_filter.shown) if department_filter is not None else [department]
    # Stundensätze für den gewählten Veranstalter, sonst den Verein; es gibt sie nur für ihn und aktive Abteilungen
    target = department_filter.department if department_filter is not None else department
    return render(
        request,
        "billing/claims.html",
        {
            "department": target,
            "scope": scope,
            "months": [(item, organizers.scope_of(item), row) for item, row in services.organizers_months(shown)],
            "department_filter": department_filter,
            "target": target,
            "rates_link": target is None or target.is_active,
        },
    )


@login_required
@areas.area_scoped
def review_page(request: HttpRequest, scope: str, month: str) -> HttpResponse:
    """Prüfansicht eines Monats: Abrechnungen mit Status und alle Zeilen nach Termin gruppiert."""
    department = _review_organizer(request, scope)
    first = _month_param(month)
    claims = list(
        Claim.objects.filter(department=department, month=first)
        .select_related("person")
        .order_by("person__last_name", "person__first_name", "pk")
    )
    may_decide = rights.decide_check(request.user, department)
    submitted = [claim for claim in claims if claim.status == ClaimStatus.SUBMITTED]
    deciders = rights.decider_persons(submitted) if submitted else {}
    return render(
        request,
        "billing/review.html",
        {
            "department": department,
            "scope": scope,
            "month": first,
            "claims": [(claim, may_decide(claim), claim.pk in deciders and not deciders[claim.pk]) for claim in claims],
            "groups": review.review(department, first),
            "has_approved": any(claim.status == ClaimStatus.APPROVED for claim in claims),
            "all_organizers": people_rights.is_club_head(request.user),
            "url": request.get_full_path(),
            "department_filter": _organizer_filter(request, scope, rights.review_organizers),
        },
    )


def _claim(request: HttpRequest, pk: int) -> Claim:
    """Abrechnung, wenn der Benutzer sie sieht; sonst 404."""
    claim = get_object_or_404(services.claim_queryset(), pk=pk)
    if not rights.can_view_claim(request.user, claim):
        raise Http404
    return claim


def _claim_page(
    request: HttpRequest, claim: Claim, *, return_form: ReturnForm | None = None, confirm: bool = False
) -> HttpResponse:
    can_decide = rights.can_decide(request.user, claim)
    nobody = claim.status == ClaimStatus.SUBMITTED and not rights.decider_persons([claim])[claim.pk]
    can_review = rights.can_review(request.user, claim.department)
    if can_review and not rights.can_submit(request.user, claim.person):
        areas.assign_area(request, claim.department)
    return render(
        request,
        "billing/claim_detail.html",
        {
            "claim": claim,
            "view": services.claim_view(claim),
            "can_decide": can_decide,
            "can_approve": can_decide and claim.status == ClaimStatus.SUBMITTED,
            "nobody_can_approve": nobody,
            "return_form": return_form or ReturnForm(),
            "confirm_return": confirm,
            "back_url": areas.area_url(request, "billing_review", claim.department, f"{claim.month:%Y-%m}")
            if can_review
            else reverse("my_claims"),
            "back_label": "Prüfansicht" if can_review else "Meine Abrechnung",
        },
    )


@login_required
def claim_detail(request: HttpRequest, pk: int) -> HttpResponse:
    return _claim_page(request, _claim(request, pk))


def _next_or(request: HttpRequest, fallback: str) -> str:
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


@login_required
@require_POST
def claim_approve(request: HttpRequest, pk: int) -> HttpResponse:
    """Freigeben: 404 ohne Sicht, 403 für Sichtbares ohne Recht (die Person selbst, eigene ohne Einstellung)."""
    claim = _claim(request, pk)
    if not people_rights.can_approve(request.user, claim.department, claim.person):
        raise PermissionDenied
    try:
        services.approve(claim, request.user)
    except services.BillingError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(
            request,
            f"Abrechnung von {claim.person.display_name} für {dateformat.format(claim.month, 'F Y')} freigegeben.",
        )
    return redirect(_next_or(request, areas.keep_origin(request, reverse("billing_claim", args=[claim.pk]))))


@login_required
def claim_return(request: HttpRequest, pk: int) -> HttpResponse:
    """Zurückgeben mit Rückmeldung. GET (ohne JavaScript) zeigt die Rückfrage; eine freigegebene Abrechnung wird erst
    nach Bestätigung (``confirmed``) zurückgegeben, weil das PDF schon weitergegeben sein kann."""
    claim = _claim(request, pk)
    if not people_rights.can_approve(request.user, claim.department, claim.person):
        raise PermissionDenied
    if request.method != "POST":
        return _claim_page(request, claim, confirm=True)
    form = ReturnForm(request.POST)
    if not form.is_valid() or (claim.status == ClaimStatus.APPROVED and not request.POST.get("confirmed")):
        return _claim_page(request, claim, return_form=form, confirm=True)
    try:
        services.send_back(claim, request.user, form.cleaned_data["feedback"])
    except services.BillingError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(
            request,
            f"Abrechnung von {claim.person.display_name} für {dateformat.format(claim.month, 'F Y')} zurückgegeben.",
        )
    return redirect(areas.keep_origin(request, reverse("billing_claim", args=[claim.pk])))


# Downloads


def _download(content: bytes, content_type: str, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def claim_pdf(request: HttpRequest, pk: int) -> HttpResponse:
    """PDF: nur für freigegebene Abrechnungen und wer sie sieht; sonst 404."""
    claim = _claim(request, pk)
    if claim.status != ClaimStatus.APPROVED:
        raise Http404
    content = pdf.claim_pdf(claim)
    pdf.log_download(claim, request.user)
    return _download(content, pdf.CONTENT_TYPE, pdf.filename(claim))


@login_required
def claims_csv(request: HttpRequest, scope: str, month: str) -> HttpResponse:
    department = _review_organizer(request, scope)
    first = _month_param(month)
    content = export.claims_csv(department, first).encode()
    export.log_download(department, first, request.user)
    return _download(content, export.CONTENT_TYPE, export.filename(department, first))


@login_required
def all_claims_csv(request: HttpRequest, month: str) -> HttpResponse:
    """CSV über alle Veranstalter: nur Vereinsleiter, sonst 404."""
    if not people_rights.is_club_head(request.user):
        raise Http404
    first = _month_param(month)
    content = export.all_claims_csv(first).encode()
    export.log_all_download(first, request.user)
    return _download(content, export.CONTENT_TYPE, export.all_filename(first))
