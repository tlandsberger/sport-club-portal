"""Antragsformular in Schritten, ohne JavaScript: öffentlich „Mitglied werden“ (``apply``, Bestätigung per Mail über
``apply_confirm``) und unter „Ich“ (``my_apply``). Der Zwischenstand liegt in der Sitzung, Kontoinhaber und IBAN
dort verschlüsselt. Jeder Schritt ist ein POST mit ``step`` (der angezeigte Schritt) und ``action`` („next“, „back“,
„submit“, „cancel“); danach Weiterleitung auf dieselbe Adresse. Fachlogik in ``services``."""

from __future__ import annotations

import secrets
import time
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.utils.cache import add_never_cache_headers

from portal.club.models import Club, Department
from portal.core import crypto
from portal.core.middleware import client_ip
from portal.people import rights as people_rights
from portal.people import services as people_services
from portal.people.models import Person

from . import mandates, resignation, services
from .apply_forms import NEW, ConsentsForm, MandateForm, MembershipsForm, PersonForm, SummaryForm, WhomForm
from .mandates_validation import mask_iban
from .models import Tariff

NOINDEX = "noindex, nofollow"
STEP_LABELS = {
    "whom": "Für wen",
    "person": "Person",
    "memberships": "Mitgliedschaften",
    "consents": "Einwilligungen",
    "mandate": "SEPA-Mandat",
    "summary": "Zusammenfassung",
}


def _decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return crypto.decrypt(token)
    except crypto.DecryptError:
        return ""


class Wizard:
    """Zwischenstand eines Antrags in der Sitzung und die Schritte, die dazu gehören."""

    def __init__(self, request: HttpRequest, *, own: bool) -> None:
        self.request = request
        self.own = own
        self.key = services.OWN_FORM_STATE_KEY if own else services.FORM_STATE_KEY
        self.state: dict[str, Any] = dict(request.session.get(self.key) or {})
        self.user = request.user if own else None
        self.own_person = people_rights.person_of(request.user) if own else None
        if self.state and time.time() - float(self.state.get("at") or 0) > services.FORM_STATE_MAX_AGE:
            # Zwischenstand älter als 2 Stunden: verwerfen (auch für angemeldete Benutzer, deren Sitzung länger gilt).
            self.clear()
            messages.info(request, "Dein Zwischenstand war älter als 2 Stunden und wurde verworfen. Bitte fang neu an.")

    # Zustand

    def save(self) -> None:
        """Zwischenstand speichern. Ohne Anmeldung endet die ganze Sitzung 2 Stunden nach dem letzten Schritt; der
        tägliche Job ``portal.core.scheduler.run_daily_jobs`` löscht abgelaufene Sitzungen dann aus der Datenbank."""
        self.state["at"] = time.time()
        self.state.setdefault("key", secrets.token_urlsafe(24))
        self.request.session[self.key] = self.state
        if not self.request.user.is_authenticated:
            self.request.session.set_expiry(services.FORM_STATE_MAX_AGE)

    def clear(self) -> None:
        self.request.session.pop(self.key, None)
        self.state = {}

    # Person

    def person(self) -> Person | None:
        """Vorhandene Person (unter „Ich“ gewählt), sonst ``None`` (neue Person)."""
        whom = self.state.get("whom")
        if not self.own or whom in (None, NEW):
            return None
        return next((item for item in services.applicable_persons(self.user) if item.pk == whom), None)

    def birth_date(self) -> Any:
        person = self.person()
        if person is not None:
            return person.birth_date
        return services._date((self.state.get("applicant") or {}).get("birth_date"))

    def chosen_departments(self) -> list[Department]:
        ids = [int(key) for key in self.state.get("departments") or {}]
        return list(Department.objects.filter(pk__in=ids).order_by("position", "name"))

    def requests_club(self) -> bool:
        return self.state.get("club_tariff") is not None and not services.is_club_member(self.person())

    def kept_mandate(self) -> Any:
        """Laufendes SEPA-Mandat der gewählten Person (nur unter „Ich“): Der Schritt „SEPA-Mandat“ entfällt."""
        if not self.own:
            return None
        person = self.person()
        return mandates.active_of(person) if person is not None else None

    def consent_templates(self) -> list[Any]:
        if "memberships_done" not in self.state:
            return []
        return services.consent_templates(club=self.requests_club(), departments=self.chosen_departments())

    # Schritte

    def steps(self) -> list[str]:
        steps = ["whom"] if self.own else []
        if not self.own or self.state.get("whom") == NEW:
            steps.append("person")
        steps.append("memberships")
        if self.consent_templates():
            steps.append("consents")
        if self.kept_mandate() is None:
            steps.append("mandate")
        return [*steps, "summary"]

    def current(self) -> str:
        steps = self.steps()
        step = self.state.get("step")
        return step if step in steps else steps[0]

    def move(self, offset: int) -> None:
        steps = self.steps()
        index = steps.index(self.current()) + offset
        self.state["step"] = steps[max(0, min(index, len(steps) - 1))]

    # Formulare

    def form(self, step: str, data: Any = None) -> Any:
        state = self.state
        if step == "whom":
            if self.own_person is None:
                raise Http404
            persons = services.applicable_persons(self.user)
            initial = {"whom": str(state["whom"])} if "whom" in state else {}
            return WhomForm(
                data,
                persons=persons,
                own=self.own_person,
                with_new=services.can_apply_for_new(self.user),
                initial=initial,
            )
        if step == "person":
            initial = PersonForm.initial_from(state.get("applicant"), state.get("guardian"))
            return PersonForm(data, with_guardian=not self.own, only_minor=self.own, initial=initial)
        if step == "memberships":
            person, born = self.person(), self.birth_date()
            club = (
                None
                if services.is_club_member(person)
                else services.tariff_choices(None, person=person, birth_date=born)
            )
            departments = [
                (department, found)
                for department in services.offered_departments(person)
                if (found := services.tariff_choices(department, person=person, birth_date=born))
            ]
            initial = MembershipsForm.initial_from(state.get("club_tariff"), state.get("departments") or {})
            return MembershipsForm(data, club_tariffs=club, departments=departments, initial=initial)
        if step == "consents":
            return ConsentsForm(
                data, templates=self.consent_templates(), initial=ConsentsForm.initial_from(state.get("consents") or {})
            )
        if step == "mandate":
            stored = state.get("mandate") or {}
            initial = {
                "account_holder": _decrypt(stored.get("holder", "")),
                "iban": _decrypt(stored.get("iban", "")),
                "bic": stored.get("bic", ""),
                "agreed": stored.get("agreed", False),
            }
            return MandateForm(data, initial=initial)
        return SummaryForm(data, honeypot=not self.own)

    def store(self, step: str, form: Any) -> None:
        state = self.state
        if step == "whom":
            whom = form.cleaned_data["whom"]
            new = NEW if whom == NEW else int(whom)
            if state.get("whom") != new:
                # Andere Person: Mitgliedschaften und Einwilligungen passen nicht mehr.
                for name in ("applicant", "guardian", "club_tariff", "departments", "consents", "memberships_done"):
                    state.pop(name, None)
            state["whom"] = new
        elif step == "person":
            state["applicant"], state["guardian"] = form.values()
        elif step == "memberships":
            state["club_tariff"], state["departments"] = form.values()
            state["memberships_done"] = True
            # Nur Antworten und angezeigte Versionen der Vorlagen behalten, die zur Auswahl noch gehören.
            valid = {str(template.pk) for template, _ in self.consent_templates()}
            for name in ("consents", "consent_versions"):
                if name in state:
                    state[name] = {key: value for key, value in state[name].items() if key in valid}
        elif step == "consents":
            state["consents"] = form.values()
            state["consent_versions"] = form.shown_versions()
        elif step == "mandate":
            data = form.cleaned_data
            state["mandate"] = {
                "holder": crypto.encrypt(data["account_holder"]),
                "iban": crypto.encrypt(data["iban"]),
                "bic": data["bic"],
                "agreed": data["agreed"],
                "text_hash": form.shown_hash(),
            }

    def data(self, summary: SummaryForm) -> dict[str, Any]:
        """Eingaben für ``services.submit_public`` bzw. ``submit_own``."""
        state = self.state
        mandate = state.get("mandate") or {}
        return {
            "applicant": state.get("applicant") or {},
            "guardian": state.get("guardian"),
            "club_tariff": state.get("club_tariff"),
            "departments": state.get("departments") or {},
            "consents": state.get("consents") or {},
            "consent_versions": state.get("consent_versions") or {},
            "mandate": {
                "holder": _decrypt(mandate.get("holder", "")),
                "iban": _decrypt(mandate.get("iban", "")),
                "bic": mandate.get("bic", ""),
                "agreed": mandate.get("agreed", False),
                "text_hash": mandate.get("text_hash"),
            },
            "form_key": state.get("key", ""),
            "terms_accepted": summary.cleaned_data.get("terms_accepted", False),
            "website": summary.data.get("website", ""),
        }

    # Anzeige

    def summary(self) -> dict[str, Any]:
        state = self.state
        person = self.person()
        tariffs = {item.pk: item for item in Tariff.objects.select_related("department")}
        items: list[tuple[str, Tariff | None]] = []
        if self.requests_club():
            items.append(("Verein", tariffs.get(state["club_tariff"])))
        departments = self.chosen_departments()
        for department in departments:
            items.append((department.name, tariffs.get((state.get("departments") or {})[str(department.pk)])))
        rules = []
        club_rule = resignation.notice_rule_for(None)
        if club_rule is not None:
            rules.append(("Verein", club_rule))
        for department in departments:
            rule = resignation.notice_rule_for(department)
            if rule is not None and rule.department_id is not None:
                rules.append((department.name, rule))
        answers = state.get("consents") or {}
        consents = [(template.name, answers.get(str(template.pk))) for template, _ in self.consent_templates()]
        mandate = state.get("mandate") or {}
        born = self.birth_date()
        kept = self.kept_mandate()
        return {
            "kept_mandate": kept,
            "kept_masked": mandates.masked(kept) if kept is not None else "",
            "kept_own": kept is not None and person == self.own_person,
            "person": person,
            "birth_label": born.strftime("%d.%m.%Y") if born else "",
            "applicant": state.get("applicant") or {},
            "guardian": state.get("guardian") if not self.own else None,
            "items": items,
            "rules": rules,
            "consents": consents,
            "holder": _decrypt(mandate.get("holder", "")),
            "iban_masked": mask_iban(_decrypt(mandate.get("iban", ""))),
            "bic": mandate.get("bic", ""),
            "privacy_url": Club.load().privacy_url,
        }

    def back_to(self, problem: services.StaleError) -> dict[str, Any]:
        """Einwilligungen oder Mandatstext haben sich geändert: zurück zu dem Schritt, Antwort bzw. Zustimmung neu."""
        if problem.step == "consents":
            self.state.pop("consents", None)
            self.state.pop("consent_versions", None)
        else:
            (self.state.get("mandate") or {}).pop("agreed", None)
        self.state["step"] = problem.step
        self.save()
        return self.context(self.form(self.current()), problem.messages)

    def context(self, form: Any, errors: list[str] | None = None) -> dict[str, Any]:
        step = self.current()
        steps = self.steps()
        context: dict[str, Any] = {
            "step": step,
            "form": form,
            "errors": errors or [],
            "steps": [(name, STEP_LABELS[name]) for name in steps],
            "step_index": steps.index(step),
            "first": steps.index(step) == 0,
            "own": self.own,
        }
        if step == "memberships":
            context["club_member"] = services.is_club_member(self.person())
        if step == "mandate":
            context["mandate_text"] = services.mandate_text(reference=services.REFERENCE_LATER)
        if step == "summary":
            context.update(self.summary())
        return context


def _handle(request: HttpRequest, wizard: Wizard, render_step: Any, submit: Any) -> HttpResponse:
    """Gemeinsamer Ablauf: GET zeigt den aktuellen Schritt, POST speichert ihn und geht weiter oder zurück."""
    if request.method == "GET":
        step = wizard.current()
        return render_step(wizard.context(wizard.form(step)))
    action = request.POST.get("action", "")
    if action == "cancel":
        wizard.clear()
        return redirect(request.path)
    step = wizard.current()
    if request.POST.get("step") != step:
        # Veraltete Seite (anderer Tab, Zurück im Browser): den aktuellen Schritt zeigen.
        return redirect(request.path)
    if action == "back":
        wizard.move(-1)
        wizard.save()
        return redirect(request.path)
    form = wizard.form(step, request.POST)
    if not form.is_valid():
        return render_step(wizard.context(form))
    if step == "summary":
        if action != "submit":
            return redirect(request.path)
        return submit(form)
    wizard.store(step, form)
    wizard.move(1)
    wizard.save()
    return redirect(request.path)


def _public(request: HttpRequest, template: str, context: dict[str, Any], status: int = 200) -> HttpResponse:
    response = render(request, template, context, status=status)
    response["X-Robots-Tag"] = NOINDEX
    add_never_cache_headers(response)
    return response


def apply(request: HttpRequest) -> HttpResponse:
    """Öffentliches Antragsformular „Mitglied werden“ (ohne Anmeldung). Geschlossen (aus oder Voraussetzungen fehlen):
    nur ein Hinweis. Nach dem Absenden für jede Adresse dieselbe Seite „Bitte bestätige …“."""
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])
    if not services.accepting():
        return _public(request, "membership/apply_closed.html", {})
    wizard = Wizard(request, own=False)

    def render_step(context: dict[str, Any]) -> HttpResponse:
        return _public(request, "membership/apply.html", context)

    def submit(form: SummaryForm) -> HttpResponse:
        try:
            services.submit_public(wizard.data(form), ip=client_ip(request.META))
        except services.StaleError as problem:
            return render_step(wizard.back_to(problem))
        except ValidationError as problem:
            return render_step(wizard.context(form, problem.messages))
        wizard.clear()
        return _public(request, "membership/apply_done.html", {"days": services.CONFIRM_DAYS})

    return _handle(request, wizard, render_step, submit)


def apply_confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Bestätigungslink aus der Mail: GET zeigt nur den Knopf (Mail-Scanner bestätigen nichts), POST bestätigt.
    Doppelt geöffnet: Hinweis „schon bestätigt“; unbekannt oder abgelaufen: verständliche Seite (404)."""
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])
    found, state = services.token_state(token)
    if found is None:
        return _public(
            request, "membership/apply_confirm.html", {"state": "invalid", "days": services.CONFIRM_DAYS}, status=404
        )
    if request.method == "POST" and state == "open":
        found = services.confirm(token)
        if found is None:
            return _public(
                request,
                "membership/apply_confirm.html",
                {"state": "invalid", "days": services.CONFIRM_DAYS},
                status=404,
            )
        return _public(request, "membership/apply_confirm.html", {"state": "done", "found": found})
    return _public(request, "membership/apply_confirm.html", {"state": state, "found": found})


@login_required
def my_apply(request: HttpRequest) -> HttpResponse:
    """„Mitgliedschaft beantragen“ unter „Ich“: für sich, vertretene Personen oder ein neues Kind; ohne Bestätigung
    per Mail. Minderjährige mit eigenem Zugang sehen nur einen Hinweis (für sie beantragt ein Vertreter)."""
    own = people_rights.person_of(request.user)
    if own is None:
        raise Http404
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    def page(context: dict[str, Any]) -> HttpResponse:
        return render(request, "membership/my_apply.html", context)

    if not services.accepting():
        return page({"closed": True})
    persons = services.applicable_persons(request.user)
    if not persons and not services.can_apply_for_new(request.user):
        if request.method == "POST":
            raise PermissionDenied
        return page({"blocked": True})
    wizard = Wizard(request, own=True)
    if isinstance(wizard.state.get("whom"), int) and wizard.person() is None:
        # Die gewählte Person ist nicht (mehr) erlaubt: von vorn.
        wizard.clear()
    if request.method == "POST" and request.POST.get("step") == "whom" and request.POST.get("action") == "next":
        wanted = request.POST.get("whom", "")
        if wanted != NEW and wanted.isdigit() and all(person.pk != int(wanted) for person in persons):
            family = {person.pk for person in people_services.family_of(own)}
            raise PermissionDenied if int(wanted) in family else Http404

    def submit(form: SummaryForm) -> HttpResponse:
        person = wizard.person()
        try:
            found = services.submit_own(person, wizard.data(form), by=request.user)
        except services.StaleError as problem:
            return page(wizard.back_to(problem))
        except ValidationError as problem:
            return page(wizard.context(form, problem.messages))
        wizard.clear()
        messages.success(
            request,
            f"Mitgliedsantrag für {found.display_name} gestellt. Über den Antrag entscheidet die Vereinsleitung.",
        )
        return redirect("my_membership")

    return _handle(request, wizard, page, submit)
