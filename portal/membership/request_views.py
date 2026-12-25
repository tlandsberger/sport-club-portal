"""Reiter „Anträge“ (offen/entschieden) und Seite eines Mitgliedsantrags mit möglichen Doppelungen, Feldvergleich und
Entscheidung. Sehen dürfen Vereinsleiter und -administratoren (sonst 404), entscheiden nur Vereinsleiter (POST sonst
403); entschieden wird über ``services.decide``."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from portal.compliance.models import Template
from portal.core import audit
from portal.people.models import Gender, Person

from . import mandates, rights, services
from .decide_forms import DecideForm
from .models import MembershipRequest, RequestStatus
from .views import _guard

DECIDED = "entschieden"
DECIDED_PER_PAGE = 50


@login_required
def requests_page(request: HttpRequest) -> HttpResponse:
    """Reiter „Anträge“: offene (älteste zuerst, vollständig) bzw. entschiedene Mitgliedsanträge (seitenweise), ohne
    unbestätigte; feste Zahl Abfragen."""
    can_edit = _guard(request)
    decided = request.GET.get("stand") == DECIDED
    page = None
    if decided:
        page = Paginator(services.decided_requests(), DECIDED_PER_PAGE).get_page(request.GET.get("seite"))
    rows = list(page.object_list if page else services.open_requests())
    url = reverse("membership_requests")
    filters = [("Offen", url, not decided), ("Entschieden", f"{url}?stand={DECIDED}", decided)]
    context = {
        "tab": "requests",
        "can_edit": can_edit,
        "rows": rows,
        "decided": decided,
        "filters": filters,
        "page": page,
    }
    return render(request, "membership/requests.html", context)


def _pick(value: Any, candidates: list[Person]) -> tuple[Person | None, bool]:
    """Gewählte Doppelung aus ``value`` (ID); liefert die Person und ob der Wert ungültig war."""
    if value in (None, ""):
        return None, False
    found = next((person for person in candidates if str(person.pk) == str(value)), None)
    return found, found is None


def _applicant_rows(found: MembershipRequest) -> list[tuple[str, Any]]:
    rows = []
    labels = audit.labels_for(Person, services.APPLICANT_FIELDS)
    for name in services.APPLICANT_FIELDS:
        value = getattr(found.person, name) if found.person is not None else services.applicant_value(found, name)
        if name == "gender":
            value = Gender(value).label if value in Gender.values else ""
        rows.append((labels[name], value))
    return rows


def _consent_rows(found: MembershipRequest) -> list[tuple[str, bool]]:
    names = dict(Template.objects.filter(pk__in=[e["template"] for e in found.consents]).values_list("pk", "name"))
    return [(names.get(int(entry["template"]), "–"), bool(entry["granted"])) for entry in found.consents]


@login_required
def request_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Seite eines Mitgliedsantrags. Zusammenführen: ``?ziel=<ID>`` bzw. ``?vertreter=<ID>`` wählt eine der möglichen
    Doppelungen (im Formular als verdeckte Felder), dann zeigt die Seite den Feldvergleich."""
    can_edit = _guard(request)
    found = get_object_or_404(
        MembershipRequest.objects.exclude(status=RequestStatus.DRAFT).select_related(
            "person", "submitted_by__person", "decided_by__person"
        ),
        pk=pk,
    )
    items = list(found.items.select_related("department", "tariff"))
    is_open = found.status == RequestStatus.SUBMITTED and found.decided_at is None
    candidates = services.duplicates(found) if is_open else []
    guardian_candidates = services.guardian_duplicates(found) if is_open else []
    source = request.POST if request.method == "POST" else request.GET
    target, bad_target = _pick(source.get("target", source.get("ziel")), candidates)
    guardian_target, bad_guardian = _pick(source.get("guardian_target", source.get("vertreter")), guardian_candidates)
    rows = services.compare(found, target) if target is not None else []
    own_matter = can_edit and services.is_own_matter(request.user, found, target, guardian_target)
    if request.method == "POST" and own_matter:
        raise PermissionDenied
    subject = found.person or target
    no_mandate = is_open and not found.iban_encrypted and (subject is None or mandates.active_of(subject) is None)
    form = None
    if can_edit and is_open and not own_matter:
        initial = {
            "target": target.pk if target else "",
            "guardian_target": guardian_target.pk if guardian_target else "",
        }
        data = request.POST if request.method == "POST" else None
        form = DecideForm(data, found=found, items=items, rows=rows, today=timezone.localdate(), initial=initial)
    if request.method == "POST":
        if form is None:
            messages.error(request, services.ALREADY_DECIDED)
        elif bad_target or bad_guardian:
            form.add_error(None, services.TARGET_UNKNOWN)
        elif form.is_valid():
            try:
                decided = services.decide(
                    found,
                    items=form.decisions(),
                    target=target,
                    field_choices=form.field_choices(),
                    guardian_target=guardian_target,
                    by=request.user,
                )
            except ValidationError as problem:
                if target is not None:  # Feldwahl ist zurückgerollt, die Anzeige soll den gespeicherten Stand zeigen
                    target.refresh_from_db()
                form.add_error(None, problem)
            else:
                messages.success(
                    request, f"Mitgliedsantrag für {decided.display_name} entschieden: {decided.get_status_display()}."
                )
                for note in decided.notes:
                    messages.warning(request, note)
                return redirect("membership_requests")
    context = {
        "found": found,
        "items": items,
        "is_open": is_open,
        "can_edit": can_edit,
        "applicant": _applicant_rows(found),
        "consents": _consent_rows(found),
        "iban": services.masked_iban(found),
        "candidates": candidates,
        "guardian_candidates": guardian_candidates,
        "target": target,
        "guardian_target": guardian_target,
        "rows": rows,
        "form": form,
        "own_matter": own_matter and is_open,
        "own_matter_text": services.OWN_MATTER,
        "waiting_text": services.NO_OTHER_HEAD
        if own_matter and is_open and not rights.has_other_head(request.user)
        else "",
        "no_mandate": no_mandate,
        "subject_club": services.club_membership_of(subject) if is_open else None,
        "url": reverse("membership_request", args=[found.pk]),
    }
    return render(request, "membership/request.html", context)
