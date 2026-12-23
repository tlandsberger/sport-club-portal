"""Personenverwaltung, eigene Felder der Abteilungen und „Meine Daten“.

Rechte nur über ``rights.py``: Person außerhalb von ``visible_persons`` → 404, sichtbar ohne Recht → 403.
Fachliche Fehler der Services (``MembershipError``, ``ValidationError``) erscheinen im Formular.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import Q, QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.accounts import services as accounts
from portal.accounts.forms import EmailChangeForm
from portal.club.models import Department
from portal.club.services import (
    MAIL_NOT_SENT_WARNING,
    active_departments,
    is_multi_department,
    mail_needs_setup,
    single_department,
)
from portal.core import areas, audit, ordering

from . import csv_import, fields, rights, services
from .forms import (
    ClubJoinForm,
    ContactForm,
    DepartmentJoinForm,
    FieldDefinitionForm,
    InviteForm,
    LeaveForm,
    MemberNumberForm,
    OptionForm,
    PersonForm,
    RepresentationForm,
    RoleForm,
)
from .models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    FieldOption,
    FieldType,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)

logger = logging.getLogger(__name__)

PERSONS_PER_PAGE = 50
MEMBER_FILTERS = {"club_member": "Vereinsmitglied", "department_member": "Abteilungsmitglied"}


def _visible_person(request: HttpRequest, pk: int) -> Person:
    person = get_object_or_404(Person, pk=pk)
    if not rights.can_view_person(request.user, person):
        raise Http404
    # Seiten der Person gehören zum Bereich, aus dem man kommt (``?bereich=``), sonst zum Verein bei Vereinsrecht
    areas.assign_area(request, None)
    return person


def _club_area(request: HttpRequest) -> bool:
    """Vereinsaktionen (Mitgliedschaften, Rumpfdaten, Person löschen, Auskunft) zeigt die Personenseite nicht im Bereich
    einer Abteilung, dort nur Abteilungsaktionen (Spec 5.4); die Rechte bleiben unverändert."""
    return areas.current_area(request).kind != "department"


def _require(allowed: bool) -> None:
    if not allowed:
        raise PermissionDenied


def _form_errors(form: Any, error: Exception) -> None:
    for message in getattr(error, "messages", None) or [str(error)]:
        form.add_error(None, message)


def _detail(request: HttpRequest, person: Person, anchor: str = "") -> HttpResponse:
    """Zurück zur Personenseite, im selben Bereich."""
    return redirect(reverse("people:detail", args=[person.pk]) + areas.origin_query(request) + anchor)


def _form_page(request: HttpRequest, template: str, person: Person | None, form: Any, **extra: Any) -> HttpResponse:
    return render(request, template, {"person": person, "form": form, **extra})


# Liste


@login_required
def person_list_start(request: HttpRequest) -> HttpResponse:
    """Alte Adresse ohne Bereich: Abteilungsfilter einer eigenen Abteilung → deren Bereich, sonst der Verein, sonst
    die erste eigene Abteilung; weitere Parameter bleiben. Ohne Amt die Liste wie bisher (eigene und vertretene
    Personen)."""
    own = [area.scope for area in areas.request_areas(request) if area.scope is not None]
    query = request.GET.copy()
    wanted = query.get("abteilung", "")
    if wanted and wanted != areas.CLUB_SCOPE and wanted in own:
        scope = wanted
    elif areas.CLUB_SCOPE in own:
        scope = areas.CLUB_SCOPE
    elif own:
        scope = own[0]
    else:
        return _person_list(request)
    if scope != areas.CLUB_SCOPE:
        query.pop("abteilung", None)
    return areas.keep_method_redirect(
        request, areas.with_query(reverse("people:list", args=[scope]), query.urlencode())
    )


@login_required
@areas.area_scoped(substitute=False)
def person_list(request: HttpRequest, scope: str) -> HttpResponse:
    """Personen eines Bereichs: im Verein alle (Filter „Abteilung“), in einer Abteilung die Personen mit Bezug zu ihr.
    Ohne Recht auf den Bereich 404."""
    _require(rights.person_of(request.user) is not None)
    if scope == areas.CLUB_SCOPE:
        if not rights.is_club_manager(request.user):
            raise Http404
        return _person_list(request, club=True)
    department = (
        rights.managed_departments(request.user)
        .filter(pk=int(scope) if scope.isascii() and scope.isdigit() else 0)
        .first()
    )
    if department is None:
        raise Http404
    return _person_list(request, department=department)


def _person_list(request: HttpRequest, *, club: bool = False, department: Department | None = None) -> HttpResponse:
    """Liste im Verein (``club``), in einer Abteilung (``department``) oder ohne Bereich (eigene, vertretene und – wie
    bisher – die Personen verwalteter Abteilungen)."""
    _require(rights.person_of(request.user) is not None)
    persons: QuerySet[Person] = rights.visible_persons(request.user)
    if department is not None:
        persons = persons.filter(pk__in=rights.department_persons(department).values("pk"))
    # Angemeldete Filter (z. B. „Löschung vorgemerkt“) nur, wenn sie bei den sichtbaren Personen etwas finden
    extra_filters: list[dict[str, Any]] = []
    visible = persons
    for key, label, func in services.person_filters():
        if not func(visible).exists():
            continue
        active = request.GET.get(key) == "1"
        extra_filters.append({"key": key, "label": label, "active": active})
        if active:
            persons = func(persons)
    query = request.GET.get("q", "").strip()
    role = request.GET.get("rolle", "")
    multi = is_multi_department() and department is None
    selected = None
    if query:
        for word in query.split():
            persons = persons.filter(
                Q(first_name__icontains=word)
                | Q(last_name__icontains=word)
                | Q(email__icontains=word)
                | Q(club_membership__member_number__icontains=word)
            )
    # Abteilungsdaten (Zeiträume, Abteilungsrollen, Spalte, Filter) nur der verwalteten Abteilungen; Vereinsmanager
    # sehen alle, im Bereich einer Abteilung nur diese. Ein Filter auf eine Abteilung außerhalb wird ignoriert.
    manager = department is None and rights.is_club_manager(request.user)
    if department is not None:
        choices = Department.objects.filter(pk=department.pk)
    else:
        choices = active_departments() if manager else rights.managed_departments(request.user)
    scope = None if manager else set(choices.values_list("pk", flat=True))
    if role in RoleKind.values:
        roles = RoleAssignment.objects.filter(kind=role)
        if scope is not None:
            roles = roles.filter(Q(department__isnull=True) | Q(department__in=scope))
        persons = persons.filter(pk__in=roles.values("person_id"))
    elif role in MEMBER_FILTERS:
        persons = persons.filter(pk__in=services.active_members(clubwide=role == "club_member", departments=scope))
    # Im Verein: Filter „Abteilung“ mit „Verein“ (Personen ohne Abteilung) und Etikett je Zeile (Spec 5.4)
    department_filter = areas.department_filter(request, [None, *choices]) if club and multi else None
    if department_filter is not None:
        if department_filter.selected == areas.CLUB_SCOPE:
            # „Verein“: ohne Mitgliedschaft in einer aktiven Abteilung (Ruling R9), deaktivierte zählen nicht
            open_ids = [item.pk for item in choices]
            persons = persons.exclude(pk__in=services.active_members(clubwide=False, departments=open_ids))
        elif (selected := department_filter.department) is not None:
            persons = persons.filter(pk__in=rights.department_persons(selected).values("pk"))
    elif multi and (wanted := request.GET.get("abteilung", "")).isascii() and wanted.isdigit():
        selected = choices.filter(pk=int(wanted)).first()
        if selected is not None:
            persons = persons.filter(pk__in=rights.department_persons(selected).values("pk"))
    persons = persons.distinct().order_by("last_name", "first_name", "pk")
    page = Paginator(persons, PERSONS_PER_PAGE).get_page(request.GET.get("seite"))
    shown = Person.objects.filter(pk__in=[p.pk for p in page.object_list]).order_by("last_name", "first_name", "pk")
    shown = shown.prefetch_related("role_assignments__department", "department_memberships__department")
    managed = manager or bool(scope)
    # Eigene und vertretene Personen mit allen Abteilungen, wie auf ihrer Detailseite
    rows = services.person_rows(shown, departments=scope, unrestricted=rights.fully_visible_ids(request.user))
    notes = services.person_notes([row["person"].pk for row in rows], user=request.user)
    for row in rows:
        row["note"] = (notes.get(row["person"].pk) or [""])[0]
    configurable = rights.administered_departments(request.user)
    if department is not None:
        configurable = configurable.filter(pk=department.pk)
    # Vereinsaktionen (Anlegen, Importieren) nur im Bereich „Verein“ (bzw. ohne Bereich wie bisher)
    club_actions = department is None
    context = {
        "rows": rows,
        "page": page,
        "total": page.paginator.count,
        "query": query,
        "role": role,
        "role_choices": [*MEMBER_FILTERS.items(), *RoleKind.choices],
        "departments": list(choices) if multi else [],
        "department_filter": department_filter,
        "department": selected or department,
        "department_area": department,
        "can_create": manager and club_actions,
        "manages_departments": managed,
        "configurable": configurable,
        "can_import": rights.can_manage_memberships(request.user) and club_actions,
        "extra_filters": extra_filters,
        "origin": areas.origin_query(request),
    }
    return render(request, "people/person_list.html", context)


# CSV-Import: Hochladen, Zuordnen, Vorschau, Übernehmen. Die Datei (höchstens 2 MB) liegt bis zum Abschluss unter
# ``settings.IMPORT_DIR``; die Sitzung hält nur ihr Kennzeichen (``csv_import.store_upload``).

IMPORT_SESSION_KEY = "people_import"


def _import_state(request: HttpRequest) -> dict[str, Any] | None:
    state = request.session.get(IMPORT_SESSION_KEY)
    if not isinstance(state, dict) or "token" not in state:
        return None
    if not csv_import.has_upload(state["token"]):
        request.session.pop(IMPORT_SESSION_KEY, None)
        return None
    return state


def _import_finish(request: HttpRequest) -> None:
    """Datei und Sitzungseintrag entfernen (Abschluss, Abbrechen, neue Datei)."""
    state = request.session.pop(IMPORT_SESSION_KEY, None)
    if isinstance(state, dict) and "token" in state:
        csv_import.delete_upload(state["token"])


def _import_table(state: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    return csv_import.read_csv(csv_import.load_upload(state["token"]) or b"")


def _import_step(request: HttpRequest, context: dict[str, Any]) -> HttpResponse:
    state = _import_state(request)
    if state is None:
        return render(request, "people/import_upload.html", context)
    headers, rows = _import_table(state)
    if "mapping" not in state:
        suggested = csv_import.suggest_mapping(headers)
        columns = [
            {
                "index": i,
                "header": h,
                "sample": [r[i] for r in rows[:3] if i < len(r) and r[i]],
                "target": suggested.get(i, ""),
            }
            for i, h in enumerate(headers)
        ]
        return render(
            request, "people/import_mapping.html", {**context, "columns": columns, "targets": csv_import.targets()}
        )
    mapping = {int(index): target for index, target in state["mapping"].items()}
    plan = csv_import.plan_import(headers, rows, mapping)
    return render(request, "people/import_preview.html", {**context, "plan": plan, "name": state.get("name", "")})


def _import_aborted(request: HttpRequest, reason: str) -> None:
    messages.error(request, f"Der Import wurde abgebrochen, es wurde nichts übernommen: {reason}")


@login_required
def import_csv(request: HttpRequest) -> HttpResponse:
    _require(rights.can_manage_memberships(request.user))
    context: dict[str, Any] = {}
    if request.method != "POST":
        return _import_step(request, context)
    step = request.POST.get("step", "")
    state = _import_state(request)
    if step == "upload":
        _import_finish(request)
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = "Bitte wähle eine CSV-Datei aus."
        elif (upload.size or 0) > csv_import.MAX_BYTES:
            context["error"] = "Die Datei ist zu groß (höchstens 2 MB)."
        else:
            raw = upload.read()
            try:
                headers, rows = csv_import.read_csv(raw)
            except csv_import.CsvError as error:
                context["error"] = str(error)
            else:
                if not headers or not rows:
                    context["error"] = "Die Datei enthält keine Zeilen."
                else:
                    token = csv_import.store_upload(raw)
                    request.session[IMPORT_SESSION_KEY] = {"token": token, "name": upload.name}
                    return redirect("people:import")
        return _import_step(request, context)
    if state is None:
        return redirect("people:import")
    if step == "reset":
        _import_finish(request)
        return redirect("people:import")
    if step == "remap":
        state.pop("mapping", None)
        request.session[IMPORT_SESSION_KEY] = state
        return redirect("people:import")
    headers, rows = _import_table(state)
    if step == "mapping":
        valid = {key for key, _ in csv_import.targets()}
        mapping: dict[int, str] = {}
        problems: list[str] = []
        for index in range(len(headers)):
            target = request.POST.get(f"col_{index}", "")
            if target in valid:
                if target in mapping.values():
                    problems.append(f"„{dict(csv_import.targets())[target]}“ ist mehreren Spalten zugeordnet.")
                mapping[index] = target
        values = set(mapping.values())
        if "member_number" not in values and not {"first_name", "last_name"} <= values:
            problems.append("Ordne mindestens Vorname und Nachname oder die Mitgliedsnummer zu.")
        if problems:
            context["problems"] = problems
            columns = [
                {
                    "index": i,
                    "header": h,
                    "sample": [r[i] for r in rows[:3] if i < len(r) and r[i]],
                    "target": mapping.get(i, ""),
                }
                for i, h in enumerate(headers)
            ]
            return render(
                request, "people/import_mapping.html", {**context, "columns": columns, "targets": csv_import.targets()}
            )
        state["mapping"] = {str(i): t for i, t in mapping.items()}
        request.session[IMPORT_SESSION_KEY] = state
        return redirect("people:import")
    if step == "apply" and "mapping" in state:
        mapping = {int(i): t for i, t in state["mapping"].items()}
        plan = csv_import.plan_import(headers, rows, mapping)
        try:
            result = csv_import.apply_import(plan, request.user)  # type: ignore[arg-type]
        except (services.MembershipError, ValidationError) as exc:
            _import_aborted(request, " ".join(getattr(exc, "messages", [str(exc)])))
        except DatabaseError:
            logger.exception("CSV-Import abgebrochen")
            messages.error(
                request,
                "Der Import wurde abgebrochen, es wurde nichts übernommen. "
                "Bitte versuche es noch einmal oder wende dich an die Technik.",
            )
        else:
            _import_finish(request)
            return render(request, "people/import_done.html", {"result": result, "skipped": len(plan.errors)})
        return redirect("people:import")
    return redirect("people:import")


# Anlegen, ansehen, bearbeiten


@login_required
def person_create(request: HttpRequest) -> HttpResponse:
    _require(rights.is_club_manager(request.user))
    form = PersonForm(request.POST or None)
    duplicates: list[Person] = []
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        duplicates = services.find_duplicates(data["first_name"], data["last_name"], data.get("birth_date"))
        if not duplicates or request.POST.get("trotzdem"):
            person = services.create_person(data, request.user)  # type: ignore[arg-type]
            messages.success(request, f"{person} angelegt.")
            return _detail(request, person)
    return _form_page(
        request, "people/person_form.html", None, form, duplicates=duplicates, list_url=_list_url(request)
    )


@login_required
def person_detail(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    user = request.user
    manager = rights.is_club_manager(user)
    departments = rights.visible_departments(user, person)
    visible = rights.visible_persons(user)
    # Abteilungsrollen nur der sichtbaren Abteilungen, Rollen ohne Abteilung immer.
    scope = None if manager else set(departments.values_list("pk", flat=True))
    roles = [
        {"role": role, "removable": rights.can_remove_role(user, role)}
        for role in person.role_assignments.select_related("department")
        if scope is None or role.department_id is None or role.department_id in scope
    ]
    representatives = [
        {"rep": rep, "removable": rights.can_link_representation(user, rep.representative, rep.represented)}
        for rep in person.representatives.filter(representative__in=visible).select_related(
            "representative", "represented"
        )
    ]
    profiles = [
        {
            "profile": profile,
            "values": fields.display_values(profile),
            "editable": rights.can_edit_field_values(user, profile.department, person),
        }
        for profile in DepartmentProfile.objects.filter(
            person=person, department__in=departments, department__is_active=True
        ).select_related("department")
    ]
    can_manage_access = rights.can_manage_access(user, person)
    club_area = _club_area(request)
    # Rückweg der Zugangsaktionen (``weiter``), im selben Bereich
    detail_url = reverse("people:detail", args=[person.pk]) + areas.origin_query(request)
    target_user = accounts.user_of(person) if (manager or can_manage_access) else None
    context = {
        "person": person,
        "is_manager": manager,
        "role_labels": services.role_labels(person, departments=scope),
        "roles": roles,
        "club_membership": ClubMembership.objects.filter(person=person).first(),
        "periods": person.department_memberships.filter(department__in=departments).select_related("department"),
        "profiles": profiles,
        "representatives": representatives,
        "represented": person.representations.filter(represented__in=visible).select_related("represented"),
        "can_edit": rights.can_edit_core_data(user, person) and club_area,
        "can_memberships": rights.can_manage_memberships(user) and club_area,
        "can_add_role": bool(rights.assignable_roles(user, person)),
        "can_link": rights.can_link_any_representative(user, person),
        "can_manage_access": can_manage_access,
        "can_invite": can_manage_access
        and not (target_user is not None and target_user.is_active and accounts.is_set_up(target_user)),
        "target_user": target_user,
        "target_set_up": target_user is not None and accounts.is_set_up(target_user),
        "invitation": accounts.open_invitation(person) if (manager or can_manage_access) else None,
        "changes": audit.entries(person_id=person.pk)[:10] if manager else None,
        "notes": services.person_notes([person.pk], detail=True, user=user).get(person.pk, []),
        "person_actions": [
            action for action in services.person_actions(request, person) if club_area or not action.club_only
        ],
        "list_url": _list_url(request),
        "detail_url": detail_url,
        "detail_url_encoded": quote(detail_url, safe="/"),
    }
    if can_manage_access and target_user is not None:
        context.update(
            {
                "email_user": target_user,
                "email_form": EmailChangeForm(),
                "email_pending": accounts.pending_email_change(target_user),
            }
        )
    return render(request, "people/person_detail.html", context)


def _list_url(request: HttpRequest) -> str:
    """Personenliste im aktuellen Bereich; ohne Bereich die Liste wie bisher."""
    scope = areas.current_area(request).scope
    return reverse("people:list", args=[scope]) if scope else reverse("people:list_start")


@login_required
def person_edit(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    _require(rights.can_edit_core_data(request.user, person))
    form = PersonForm(request.POST or None, instance=Person.objects.get(pk=person.pk))
    if request.method == "POST" and form.is_valid():
        services.update_person(
            person,
            form.cleaned_data,
            request.user,  # type: ignore[arg-type]
            fields=(*Person.CORE_FIELDS, *Person.CONTACT_FIELDS),
        )
        messages.success(request, "Gespeichert.")
        return _detail(request, person)
    return _form_page(request, "people/person_form.html", person, form)


# Mitgliedschaften


@login_required
def club_membership(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    _require(rights.can_manage_memberships(request.user))
    membership = ClubMembership.objects.filter(person=person).first()
    active = membership is not None and membership.left_on is None
    action = request.POST.get("action", "")
    data = request.POST or None
    join = ClubJoinForm(data if action == "join" else None, prefix="eintritt")
    leave = LeaveForm(data if action == "leave" else None, prefix="austritt")
    number = MemberNumberForm(
        data if action == "number" else None,
        prefix="nummer",
        initial={"member_number": membership.member_number if membership else ""},
    )
    by = request.user
    # Welche Formulare die Seite zeigt; Fehler zu einem nicht gezeigten Formular stehen oben auf der Seite.
    shown = {"join": not active, "leave": active, "number": membership is not None}
    page_errors: list[str] = []
    if request.method == "POST":
        try:
            if action == "join" and join.is_valid():
                services.join_club(
                    person,
                    join.cleaned_data["joined_on"],
                    by,  # type: ignore[arg-type]
                    member_number=join.cleaned_data["member_number"],
                )
                messages.success(request, f"{person} ist jetzt Vereinsmitglied.")
                return _detail(request, person, "#mitgliedschaft")
            if action == "leave" and leave.is_valid():
                services.leave_club(person, leave.cleaned_data["left_on"], by)  # type: ignore[arg-type]
                messages.success(request, "Austritt eingetragen.")
                return _detail(request, person, "#mitgliedschaft")
            if action == "number" and number.is_valid():
                services.set_member_number(person, number.cleaned_data["member_number"], by)  # type: ignore[arg-type]
                messages.success(request, "Mitgliedsnummer gespeichert.")
                return _detail(request, person, "#mitgliedschaft")
        except services.MembershipError as error:
            if shown[action]:
                _form_errors({"join": join, "leave": leave, "number": number}[action], error)
            else:
                page_errors.append(str(error))
    return render(
        request,
        "people/membership_form.html",
        {
            "person": person,
            "membership": membership,
            "active": active,
            "join_form": join,
            "leave_form": leave,
            "number_form": number,
            "page_errors": page_errors,
            "kind": "club",
        },
    )


@login_required
def department_join(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    _require(rights.can_manage_memberships(request.user))
    single = single_department()
    form = DepartmentJoinForm(request.POST or None, single=single)
    if request.method == "POST" and form.is_valid():
        department = form.chosen_department()
        try:
            services.join_department(person, department, form.cleaned_data["joined_on"], request.user)  # type: ignore[arg-type]
        except services.MembershipError as error:
            _form_errors(form, error)
        else:
            messages.success(request, f"{person} ist jetzt Mitglied in {department}.")
            return _detail(request, person, "#mitgliedschaft")
    return render(
        request,
        "people/membership_form.html",
        {"person": person, "join_form": form, "kind": "department_join", "single": single},
    )


@login_required
def department_leave(request: HttpRequest, pk: int, mid: int) -> HttpResponse:
    person = _visible_person(request, pk)
    membership = get_object_or_404(DepartmentMembership, pk=mid, person=person)
    _require(rights.can_manage_memberships(request.user))
    form = LeaveForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.leave_department(membership, form.cleaned_data["left_on"], request.user)  # type: ignore[arg-type]
        except services.MembershipError as error:
            _form_errors(form, error)
        else:
            messages.success(request, f"Austritt aus {membership.department} eingetragen.")
            return _detail(request, person, "#mitgliedschaft")
    return render(
        request,
        "people/membership_form.html",
        {"person": person, "leave_form": form, "membership": membership, "kind": "department_leave"},
    )


# Rollen


@login_required
def role_add(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    options = rights.assignable_roles(request.user, person)
    _require(bool(options))
    form = RoleForm(request.POST or None, options=options, multi=is_multi_department())
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            role = services.assign_role(
                person,
                data["kind"],
                data["department"],
                request.user,  # type: ignore[arg-type]
                allows_self_approval=bool(data.get("allows_self_approval")),
            )
        except services.MembershipError as error:
            _form_errors(form, error)
        else:
            messages.success(request, f"Rolle {role.get_kind_display()} vergeben.")
            return _detail(request, person, "#rollen")
    return _form_page(request, "people/role_form.html", person, form)


@require_POST
@login_required
def role_remove(request: HttpRequest, pk: int, rid: int) -> HttpResponse:
    person = _visible_person(request, pk)
    role = get_object_or_404(RoleAssignment, pk=rid, person=person)
    _require(rights.can_remove_role(request.user, role))
    services.remove_role(role, request.user)  # type: ignore[arg-type]
    messages.success(request, f"Rolle {role.get_kind_display()} entzogen.")
    return _detail(request, person, "#rollen")


# Vertreter


@login_required
def representation_add(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    user = request.user
    _require(rights.can_link_any_representative(user, person))
    already = person.representatives.values("representative_id")
    candidates = rights.linkable_representatives(user, person).exclude(pk__in=already)
    form = RepresentationForm(request.POST or None, candidates=candidates)
    if request.method == "POST" and form.is_valid():
        representative = form.cleaned_data["representative"]
        _require(rights.can_link_representation(user, representative, person))
        try:
            services.link_representative(representative, person, user)  # type: ignore[arg-type]
        except services.MembershipError as error:
            _form_errors(form, error)
        else:
            messages.success(request, f"{representative} vertritt jetzt {person}.")
            return _detail(request, person, "#vertreter")
    return _form_page(request, "people/representation_form.html", person, form)


@require_POST
@login_required
def representation_remove(request: HttpRequest, pk: int, rep_pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    rep = get_object_or_404(
        Representation.objects.select_related("representative", "represented"),
        Q(representative=person) | Q(represented=person),
        pk=rep_pk,
    )
    _require(rights.can_link_representation(request.user, rep.representative, rep.represented))
    services.unlink_representative(rep, request.user)  # type: ignore[arg-type]
    messages.success(request, f"{rep.representative} vertritt {rep.represented} nicht mehr.")
    return _detail(request, person, "#vertreter")


# Einladen


@login_required
def invite(request: HttpRequest, pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    # Wie die Zugangs-Endpunkte (``can_manage_access`` schließt ``can_invite`` ein und schützt Vereinsrollen).
    _require(rights.can_manage_access(request.user, person))
    form = InviteForm(request.POST or None, initial={"email": person.email})
    if request.method == "POST" and form.is_valid():
        link_only = request.POST.get("action") == "link"
        try:
            invitation = accounts.invite(person, form.cleaned_data["email"], request.user, send=not link_only)  # type: ignore[arg-type]
        except accounts.InvitationError as error:
            _form_errors(form, error)
        else:
            if link_only:
                response = render(
                    request,
                    "accounts/invitation_link.html",
                    {
                        "invitation": invitation,
                        "url": accounts.invitation_url(invitation),
                        "back": reverse("people:detail", args=[person.pk]),
                    },
                )
                response["Cache-Control"] = "no-store"
                return response
            if mail_needs_setup():
                messages.warning(request, MAIL_NOT_SENT_WARNING)
            else:
                messages.success(request, f"Einladung an {invitation.email} verschickt.")
            return _detail(request, person, "#zugang")
    return _form_page(request, "people/invite_form.html", person, form)


# Werte der eigenen Felder


@login_required
def field_values(request: HttpRequest, pk: int, dept_pk: int) -> HttpResponse:
    person = _visible_person(request, pk)
    department = get_object_or_404(Department, pk=dept_pk, is_active=True)
    profile = get_object_or_404(DepartmentProfile, person=person, department=department)
    _require(rights.can_edit_field_values(request.user, department, person))
    form_class = fields.form_for(department, self_service=False, profile=profile)
    form = form_class(request.POST or None, initial=fields.initial_values(profile))
    if request.method == "POST" and form.is_valid():
        try:
            fields.set_values(profile, form.cleaned_data, request.user)  # type: ignore[arg-type]
        except ValidationError as error:
            _form_errors(form, error)
        else:
            messages.success(request, "Gespeichert.")
            return _detail(request, person, f"#felder-{department.pk}")
    return render(request, "people/field_values_form.html", {"person": person, "department": department, "form": form})


# Felder einer Abteilung festlegen


def _configurable(request: HttpRequest, pk: int) -> Department:
    department = get_object_or_404(Department, pk=pk)
    _require(rights.can_configure_department(request.user, department))
    return department


@login_required
def department_fields(request: HttpRequest, pk: int) -> HttpResponse:
    department = _configurable(request, pk)
    return render(
        request,
        "people/department_fields.html",
        {"department": department, "fields": department.fields.prefetch_related("options")},
    )


@require_POST
@login_required
def department_fields_sort(request: HttpRequest, pk: int) -> HttpResponse:
    department = _configurable(request, pk)
    return ordering.handle(
        request,
        FieldDefinition,
        "position",
        "people:department_fields",
        queryset=department.fields.all(),
        back_url=areas.keep_origin(request, reverse("people:department_fields", args=[department.pk])),
    )


@login_required
def field_create(request: HttpRequest, pk: int) -> HttpResponse:
    department = _configurable(request, pk)
    form = FieldDefinitionForm(request.POST or None, initial={"is_active": True, "self_editable": False})
    if request.method == "POST" and form.is_valid():
        field = fields.create_field(department, form.cleaned_data, request.user)  # type: ignore[arg-type]
        messages.success(request, f"Feld „{field.label}“ angelegt.")
        if field.type in (FieldType.CHOICE, FieldType.MULTI_CHOICE):
            return redirect(areas.keep_origin(request, reverse("people:field_options", args=[department.pk, field.pk])))
        return redirect(areas.keep_origin(request, reverse("people:department_fields", args=[department.pk])))
    return render(request, "people/field_form.html", {"department": department, "form": form, "field": None})


def _field(request: HttpRequest, pk: int, field_pk: int) -> tuple[Department, FieldDefinition]:
    department = _configurable(request, pk)
    return department, get_object_or_404(FieldDefinition, pk=field_pk, department=department)


@login_required
def field_edit(request: HttpRequest, pk: int, field_pk: int) -> HttpResponse:
    department, field = _field(request, pk, field_pk)
    form = FieldDefinitionForm(request.POST or None, instance=FieldDefinition.objects.get(pk=field.pk))
    if request.method == "POST" and form.is_valid():
        fields.update_field(field, form.cleaned_data, request.user)  # type: ignore[arg-type]
        messages.success(request, f"Feld „{field.label}“ gespeichert.")
        return redirect(areas.keep_origin(request, reverse("people:department_fields", args=[department.pk])))
    return render(request, "people/field_form.html", {"department": department, "form": form, "field": field})


@require_POST
@login_required
def field_toggle(request: HttpRequest, pk: int, field_pk: int) -> HttpResponse:
    department, field = _field(request, pk, field_pk)
    fields.set_field_active(field, not field.is_active, request.user)  # type: ignore[arg-type]
    messages.success(request, f"Feld „{field.label}“ {'aktiviert' if field.is_active else 'deaktiviert'}.")
    return redirect(areas.keep_origin(request, reverse("people:department_fields", args=[department.pk])))


@login_required
def field_options(request: HttpRequest, pk: int, field_pk: int) -> HttpResponse:
    department, field = _field(request, pk, field_pk)
    form = OptionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            option = fields.add_option(field, form.cleaned_data["label"], request.user)  # type: ignore[arg-type]
        except ValidationError as error:
            _form_errors(form, error)
        else:
            messages.success(request, f"Auswahlwert „{option.label}“ angelegt.")
            return redirect(areas.keep_origin(request, reverse("people:field_options", args=[department.pk, field.pk])))
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "people/field_options.html",
        {
            "department": department,
            "field": field,
            "form": form,
            "options": field.options.all(),
            "confirm": int(confirm) if confirm.isascii() and confirm.isdigit() else None,
        },
    )


def _option(request: HttpRequest, pk: int, field_pk: int, option_pk: int) -> tuple[Department, FieldOption]:
    department, field = _field(request, pk, field_pk)
    return department, get_object_or_404(FieldOption, pk=option_pk, field=field)


@require_POST
@login_required
def option_rename(request: HttpRequest, pk: int, field_pk: int, option_pk: int) -> HttpResponse:
    department, option = _option(request, pk, field_pk, option_pk)
    try:
        fields.rename_option(option, request.POST.get("label", ""), request.user)  # type: ignore[arg-type]
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Auswahlwert umbenannt.")
    return redirect(
        areas.keep_origin(request, reverse("people:field_options", args=[department.pk, field_pk]))
        + f"#sort-{option.pk}"
    )


@require_POST
@login_required
def option_delete(request: HttpRequest, pk: int, field_pk: int, option_pk: int) -> HttpResponse:
    department, option = _option(request, pk, field_pk, option_pk)
    url = areas.keep_origin(request, reverse("people:field_options", args=[department.pk, field_pk]))
    if not request.POST.get("confirmed"):
        return redirect(f"{areas.with_query(url, f'loeschen={option.pk}')}#sort-{option.pk}")
    label = option.label
    fields.delete_option(option, request.user)  # type: ignore[arg-type]
    messages.success(request, f"Auswahlwert „{label}“ gelöscht.")
    return redirect(url)


@require_POST
@login_required
def field_options_sort(request: HttpRequest, pk: int, field_pk: int) -> HttpResponse:
    department, field = _field(request, pk, field_pk)
    return ordering.handle(
        request,
        FieldOption,
        "position",
        "people:field_options",
        queryset=field.options.all(),
        back_url=areas.keep_origin(request, reverse("people:field_options", args=[department.pk, field.pk])),
    )


# Meine Daten


def _my_persons(request: HttpRequest) -> list[Person]:
    own = rights.person_of(request.user)
    if own is None:
        raise PermissionDenied
    represented = Person.objects.filter(representatives__representative=own).order_by("first_name", "pk")
    return [own, *represented]


def _my_profiles(person: Person) -> list[DepartmentProfile]:
    current = services.person_departments(person)
    return [
        profile
        for profile in DepartmentProfile.objects.filter(person=person, department__is_active=True).select_related(
            "department"
        )
        if profile.department in current
    ]


@login_required
def my_data(request: HttpRequest) -> HttpResponse:
    persons = _my_persons(request)
    raw = request.POST.get("person") or request.GET.get("person") or str(persons[0].pk)
    person = next((p for p in persons if str(p.pk) == raw), None)
    if person is None:
        raise Http404
    _require(rights.can_edit_contact(request.user, person))
    section = request.POST.get("section", "contact") if request.method == "POST" else ""
    contact = ContactForm(request.POST if section == "contact" else None, instance=Person.objects.get(pk=person.pk))
    profiles = _my_profiles(person)
    field_forms: list[dict[str, Any]] = []
    for profile in profiles:
        form_class = fields.form_for(profile.department, self_service=True, profile=profile)
        key = f"fields-{profile.department.pk}"
        form = form_class(
            request.POST if section == key else None,
            initial=fields.initial_values(profile),
            prefix=f"d{profile.department.pk}",
        )
        field_forms.append({"profile": profile, "form": form, "values": fields.display_values(profile), "key": key})
    back = reverse("people:my_data") + f"?person={person.pk}"
    by = request.user
    if section == "contact" and contact.is_valid():
        services.update_person(person, contact.cleaned_data, by, fields=Person.CONTACT_FIELDS)  # type: ignore[arg-type]
        messages.success(request, "Kontaktdaten gespeichert.")
        return redirect(back + "#kontakt")
    for entry in field_forms:
        if section == entry["key"] and entry["form"].is_valid():
            try:
                fields.set_values(entry["profile"], entry["form"].cleaned_data, by, self_service=True)  # type: ignore[arg-type]
            except ValidationError as error:
                _form_errors(entry["form"], error)
            else:
                messages.success(request, "Gespeichert.")
                return redirect(back + f"#{entry['key']}")
    names = services.family_names(persons)
    context = {
        "persons": persons,
        "tabs": [(item, names[item.pk]) for item in persons] if len(persons) > 1 else [],
        "person": person,
        "contact_form": contact,
        "field_forms": field_forms,
        "role_labels": services.role_labels(person),
        "sections": services.my_data_sections(request, person),
        "club_membership": ClubMembership.objects.filter(person=person).first(),
        "departments": services.person_departments(person),
    }
    return render(request, "people/my_data.html", context)
