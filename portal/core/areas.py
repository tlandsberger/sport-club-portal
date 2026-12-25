"""Bereiche eines Benutzers: „Ich“, die Abteilungen mit Amt und der Verein (Spec 5.1), der aktuelle Bereich einer Seite
und das Menü je Bereich (Spec 5.3, 5.4).

Der Bereich einer Seite ergibt sich aus der Adresse: aus dem Veranstalter-Segment ``scope`` (``verein`` oder die ID
einer aktiven Abteilung), sonst aus einer kleinen Zuordnung von URL-Namen, sonst aus der Herkunft (``?bereich=``) bzw.
dem Veranstalter des Eintrags (``assign_area``). Seiten mit Segment nutzen ``area_scoped`` (Vereinsleitung ohne Amt in
der Abteilung → Verein mit Filter); Seiten des Vereins zeigen den Filter „Abteilung“ (``department_filter``). Die
Menüpunkte steuern die Fach-Apps über ``register_menu`` bei (in ``AppConfig.ready``) und prüfen ihre Rechte dort
bezogen auf den Veranstalter des Bereichs, über die einmal geladenen Ämter (``people.rights.offices``) nach denselben
Regeln wie ihre Rechte-Funktionen (Test ``test_menu_matches_app_rights``); ``core`` kennt nur ``people.rights`` und
``club``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import wraps
from typing import Any, Final, Literal, overload

from django.http import Http404, HttpRequest, HttpResponseBase, HttpResponseRedirect
from django.urls import reverse

from portal.club.models import Department
from portal.people import rights

CLUB_SCOPE = "verein"

AreaKind = Literal["personal", "department", "club"]


@dataclass(frozen=True)
class Item:
    """Punkt im Menü eines Bereichs; Seitenleiste und Kacheln der Startseite zeigen denselben Namen und dasselbe
    Icon."""

    label: str
    icon: str  # Bootstrap Icon, z. B. „bi-house“
    url_name: str
    description: str = ""
    active: tuple[str, ...] = ()  # weitere URL-Namen, bei denen der Punkt aktiv ist
    tile: bool = True  # auch als Kachel auf der Startseite
    args: tuple[str | int, ...] = ()  # z. B. Veranstalter-Segment
    section: str = ""  # Überschrift im Menü, z. B. „Technik“

    @property
    def url(self) -> str:
        return reverse(self.url_name, args=self.args)

    def is_active(self, url_name: str | None) -> bool:
        return url_name is not None and (url_name == self.url_name or url_name in self.active)


@dataclass(frozen=True)
class Area:
    kind: AreaKind
    department: Department | None
    label: str
    icon: str  # Bootstrap Icon; Abteilungen zeigen ihr Piktogramm, wenn sie eines haben (``department.pictogram_id``)
    scope: str | None  # Veranstalter-Segment; ``None`` bei „Ich“

    @property
    def is_personal(self) -> bool:
        return self.kind == "personal"


PERSONAL = Area("personal", None, "Ich", "bi-person", None)
CLUB = Area("club", None, "Verein", "bi-building", CLUB_SCOPE)


def department_area(department: Department) -> Area:
    return Area("department", department, department.name, "bi-people", str(department.pk))


def areas_for(user: Any, viewer: Viewer | None = None) -> list[Area]:
    """Bereiche in der Reihenfolge des Umschalters: Ich, Abteilungen (Sortierung des Vereins), Verein. Eine Abteilung
    nur mit der Rolle Abteilungsleiter oder Abteilungsadministrator dort (auch für Vereinsleiter) und nur, solange sie
    aktiv ist (``people.rights.offices``). Ohne Person (anonym, inaktiv) keine. Feste Zahl Abfragen. ``viewer``: die
    schon geladenen Ämter derselben Anfrage (``request_viewer``)."""
    if rights.person_of(user) is None:
        return []
    found = (viewer or Viewer(user)).offices
    club = [CLUB] if found.club_manager else []
    return [PERSONAL, *(department_area(department) for department in found.departments), *club]


# Seiten ohne Veranstalter-Segment, die trotzdem zu einem Bereich gehören. Seiten einer Abteilung (``pk``) gehören zu
# ihr; wer dort kein Amt hat, erreicht sie über den Verein (Abteilungen).
CLUB_PAGES = frozenset(
    {
        "club_settings",
        "club_appearance",
        "club_mail",
        "club_mail_test",
        "club_keys",
        "club_keys_export",
        "club_departments",
        "club_department_create",
        "club_department_sort",
        "club_department_edit",
        "club_pictograms",
        "club_pictogram_sort",
        "club_pictogram_delete",
        "components",
        "people:create",
        "people:import",
        "privacy:person_delete",
        "membership_requests",
        "membership_request",
        "membership_resignations",
        "membership_resignation_new",
        "membership_resignation_date",
        "membership_resignation_acknowledge",
        "membership_resignation_withdraw",
        "membership_tariffs",
        "membership_tariff_new",
        "membership_tariff_edit",
        "membership_notice_rules",
        "membership_notice_rule_department",
        "membership_sepa",
        "membership_sepa_export",
        "membership_mandate_acknowledge",
        "membership_mandate_reveal",
        "membership_person_tariff",
        "membership_mandate_paper",
        "membership_settings",
    }
)
DEPARTMENT_PAGES = frozenset(
    {
        "club_department_branding",
        "people:department_fields",
        "people:department_fields_sort",
        "people:field_create",
        "people:field_edit",
        "people:field_toggle",
        "people:field_options",
        "people:field_options_sort",
        "people:option_rename",
        "people:option_delete",
    }
)


def request_areas(request: HttpRequest) -> list[Area]:
    """``areas_for`` des angemeldeten Benutzers, einmal je Anfrage."""
    cached: list[Area] | None = getattr(request, "_portal_areas", None)
    if cached is None:
        cached = areas_for(getattr(request, "user", None), request_viewer(request))
        request._portal_areas = cached  # type: ignore[attr-defined]
    return cached


ORIGIN_PARAM = "bereich"


def current_area(request: HttpRequest) -> Area:
    """Bereich der aufgerufenen Seite: aus dem Segment ``scope``; sonst aus ``CLUB_PAGES`` bzw. ``DEPARTMENT_PAGES``;
    sonst aus dem Parameter ``bereich`` (Herkunft eines Links aus einer Liste, z. B. zur Person); sonst die Zuordnung
    der View (``assign_area``); sonst „Ich“. Nur Bereiche, die der Benutzer hat; sonst „Ich“ ohne Fehler (die Rechte
    prüft die Seite)."""
    available = {area.scope: area for area in request_areas(request)}
    match = getattr(request, "resolver_match", None)
    wanted: list[str] = []
    if match is not None:
        scope = match.kwargs.get("scope")
        if isinstance(scope, str):
            wanted.append(scope)
        elif match.view_name in DEPARTMENT_PAGES:
            # Herkunft Verein (``?bereich=verein``) geht vor, damit der Verein auch für Leiter der Abteilung bleibt.
            own = [str(match.kwargs.get("pk")), CLUB_SCOPE]
            origin = request.GET.get(ORIGIN_PARAM, "")
            wanted += [*([origin] if origin in own else []), *own]
        elif match.view_name in CLUB_PAGES:
            wanted.append(CLUB_SCOPE)
    if not wanted:
        wanted.append(request.GET.get(ORIGIN_PARAM, ""))
        assigned: Area | None = getattr(request, "_portal_current_area", None)
        if assigned is not None:
            wanted.append(str(assigned.scope))
    for key in wanted:
        if key and key in available:
            return available[key]
    return PERSONAL


def assign_area(request: HttpRequest, department: Department | None, *more: Department, strict: bool = False) -> None:
    """Seiten zu einem einzelnen Eintrag (Person, Veranstaltung, Termin, Vorlage, Nachweis, Abrechnung) tragen kein
    Segment; ihre View ordnet sie dem Veranstalter des Eintrags zu: der Abteilung, sonst dem Verein, sonst einer der
    Abteilungen ``more`` (z. B. wo die Person einer Vereinsvorlage Übungsleiter ist), sofern der Benutzer den Bereich
    hat. Ein Parameter ``bereich`` (Herkunft) geht vor. ``strict`` (Eintrag mit festem Veranstalter, Spec 5.6): Eine
    Herkunft außer dem Verein und der Abteilung des Veranstalters führt per ``WrongArea`` in den richtigen Bereich."""
    available = {area.scope: area for area in request_areas(request)}
    keys = [CLUB_SCOPE if department is None else str(department.pk), CLUB_SCOPE, *(str(item.pk) for item in more)]
    chosen = next((key for key in keys if key in available), None)
    if chosen is not None:
        request._portal_current_area = available[chosen]  # type: ignore[attr-defined]
    origin = request.GET.get(ORIGIN_PARAM, "")
    # Die Herkunft ``chosen`` (auch aus ``more``) ist schon das Ziel der Weiterleitung, sonst liefe sie im Kreis.
    if strict and request.method in ("GET", "HEAD") and origin in available and origin not in (*keys[:2], chosen):
        query = request.GET.copy()
        if chosen is None:
            del query[ORIGIN_PARAM]
        else:
            query[ORIGIN_PARAM] = chosen
        raise WrongArea(with_query(request.path, query.urlencode()))


def origin_query(request: HttpRequest) -> str:
    """``?bereich=<Segment>`` für Links aus einem Bereich auf Seiten ohne Segment (Person, Termin …), damit sie im
    selben Bereich bleiben; leer in „Ich“."""
    area = current_area(request)
    return "" if area.scope is None else f"?{ORIGIN_PARAM}={area.scope}"


def keep_origin(request: HttpRequest, url: str) -> str:
    """``url`` mit der Herkunft der Anfrage (``bereich``), wenn sie eine hatte: für Weiterleitungen nach dem Speichern
    auf Seiten ohne Segment, damit z. B. ein Vereinsleiter, der zugleich Abteilungsleiter ist, im Verein bleibt. Ohne
    Herkunft unverändert (die Zielseite ordnet sich selbst zu). Ein Anker bleibt am Ende."""
    if ORIGIN_PARAM not in request.GET or not (query := origin_query(request)):
        return url
    base, hash_, fragment = url.partition("#")
    return with_query(base, query.removeprefix("?")) + hash_ + fragment


def area_url(request: HttpRequest, url_name: str, organizer: Department | str | None, *args: str | int) -> str:
    """Seite ``url_name`` (erstes Argument das Segment) für den Veranstalter ``organizer`` (Abteilung, ``None`` für den
    Verein oder ein Segment) im aktuellen Bereich: im Verein für eine Abteilung mit dem Filter ``abteilung``, sonst
    unter dem Segment des Veranstalters. Für Links, Formular-Ziele und Weiterleitungen nach dem Speichern, damit sie
    im Bereich bleiben (keine Umwege über ``require_area``)."""
    scope = organizer if isinstance(organizer, str) else CLUB_SCOPE if organizer is None else str(organizer.pk)
    if current_area(request).kind == "club" and scope != CLUB_SCOPE:
        return f"{reverse(url_name, args=[CLUB_SCOPE, *args])}?abteilung={scope}"
    return reverse(url_name, args=[scope, *args])


def area_link(
    viewer: Viewer, url_name: str, organizer: Department | int | None, *args: str | int, query: str = ""
) -> tuple[str, str | None]:
    """Adresse der Seite ``url_name`` (erstes Argument das Segment) für den Veranstalter ``organizer`` (Abteilung bzw.
    ihre ID, ``None`` für den Verein) im richtigen Bereich des Benutzers, ohne Anfrage (z. B. für „Zu tun“): unter
    dem Segment der Abteilung, wenn er dort ein Amt hat; sonst im Verein mit dem Filter ``abteilung``, wenn er den
    Bereich „Verein“ hat (wie ``require_area``); sonst unter dem Segment des Veranstalters. Dazu das Segment des
    Bereichs, in den die Adresse führt (``None``, wenn der Benutzer ihn nicht hat). ``query``: weitere Parameter."""
    scope = CLUB_SCOPE if organizer is None else str(organizer if isinstance(organizer, int) else organizer.pk)
    available = {area.scope for area in viewer_areas(viewer)}
    if scope not in available and CLUB_SCOPE in available:
        url = with_query(reverse(url_name, args=[CLUB_SCOPE, *args]), f"{FILTER_PARAM}={scope}")
        return with_query(url, query), CLUB_SCOPE
    return with_query(reverse(url_name, args=[scope, *args]), query), scope if scope in available else None


def with_query(url: str, query: str) -> str:
    """``query`` (ohne „?“) an ``url`` anhängen, auch wenn sie schon Parameter hat."""
    return f"{url}{'&' if '?' in url else '?'}{query}" if query else url


def check_scope(scope: str) -> str:
    """Segment aus Parametern alter Adressen: ``verein`` oder eine Zahl, sonst 404 (statt eines Fehlers beim
    Zusammensetzen der Adresse)."""
    if scope != CLUB_SCOPE and not (scope.isascii() and scope.isdigit()):
        raise Http404
    return scope


def keep_method_redirect(request: HttpRequest, url: str) -> HttpResponseRedirect:
    """Weiterleitung alter Adressen: GET mit 302; andere Methoden mit 307, damit Methode und Daten erhalten bleiben."""
    response = HttpResponseRedirect(url)
    if request.method not in ("GET", "HEAD"):
        response.status_code = 307
    return response


class WrongArea(Exception):
    """Eine Seite mit festem Veranstalter wurde mit fremder Herkunft (``?bereich=``) aufgerufen; ``url`` ist dieselbe
    Seite im richtigen Bereich (``portal.core.middleware.AreaMiddleware`` leitet dorthin)."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self.url = url


def first_scope(request: HttpRequest, organizers: list[Department | None]) -> str | None:
    """Segment für Seiten ohne Segment (alte Adressen, Start-Weiterleitungen): der aktuelle Bereich (``bereich``),
    sonst der erste Bereich des Benutzers, sonst der erste Veranstalter aus ``organizers`` (Veranstalter, auf die der
    Benutzer dort ein Recht hat); ``None`` ohne Veranstalter."""
    allowed = {CLUB_SCOPE if item is None else str(item.pk) for item in organizers}
    current = current_area(request)
    for area in [current, *request_areas(request)]:
        if area.scope is not None and area.scope in allowed:
            return area.scope
    if not organizers:
        return None
    return CLUB_SCOPE if organizers[0] is None else str(organizers[0].pk)


def club_filter(request: HttpRequest, scope: str) -> Department | None:
    """Abteilung aus dem Filter ``abteilung`` auf Seiten des Vereins, für Benutzer mit dem Bereich „Verein“ (auch
    deaktivierte Abteilungen; ob die Seite sie zeigt, entscheidet sie selbst)."""
    value = request.GET.get("abteilung", "")
    if scope != CLUB_SCOPE or not (value.isascii() and value.isdigit()):
        return None
    if CLUB_SCOPE not in {area.scope for area in request_areas(request)}:
        return None
    return Department.objects.filter(pk=int(value)).first()


def require_area(request: HttpRequest, scope: str) -> str | None:
    """Adresse für eine Seite mit Abteilungssegment, auf der der Benutzer dort kein Amt hat, aber den Bereich
    „Verein“: dieselbe Seite im Verein mit dem Filter ``abteilung`` (Spec 5.2); sonst ``None`` (Verhalten der Seite
    wie bisher, die Rechte prüft sie). Nur für GET; weitere Parameter bleiben."""
    if request.method not in ("GET", "HEAD") or not (scope.isascii() and scope.isdigit()):
        return None
    available = {area.scope for area in request_areas(request)}
    if scope in available or CLUB_SCOPE not in available:
        return None
    match = getattr(request, "resolver_match", None)
    if match is None or not Department.objects.filter(pk=int(scope)).exists():
        return None
    url = reverse(match.view_name, kwargs={**match.captured_kwargs, "scope": CLUB_SCOPE})
    query = request.GET.copy()
    query["abteilung"] = scope
    return f"{url}?{query.urlencode()}"


type View = Callable[..., HttpResponseBase]


@overload
def area_scoped[V: View](view: V) -> V: ...
@overload
def area_scoped[V: View](*, substitute: bool = True) -> Callable[[V], V]: ...
def area_scoped(view: Any = None, *, substitute: bool = True) -> Any:
    """Für Views mit Segment ``scope``: Vereinsleitung ohne Amt in der Abteilung landet vor der View auf derselben Seite
    im Verein mit Filter (``require_area``); dort prüft die View mit demselben Segment dieselben Rechte (403/404 also
    eine Weiterleitung später). ``substitute``: Auf Seiten des Vereins zeigt die View mit Filter ``abteilung`` die
    Daten dieser Abteilung (sie bekommt deren Segment, der Bereich bleibt der Verein; für Seiten, die je Veranstalter
    arbeiten, mit ``department_filter(..., current=scope)``); Links und Weiterleitungen baut sie mit ``area_url``.
    Ohne ``substitute`` (Listen mit Verein und allen Abteilungen) wertet die View den Filter
    selbst aus."""

    def decorate(func: Any) -> Any:
        @wraps(func)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
            scope = kwargs.get("scope")
            if isinstance(scope, str):
                if (target := require_area(request, scope)) is not None:
                    return HttpResponseRedirect(target)
                if substitute and (department := club_filter(request, scope)) is not None:
                    kwargs["scope"] = str(department.pk)
            return func(request, *args, **kwargs)

        return wrapper

    return decorate(view) if view is not None else decorate


# Menü je Bereich


class Slot:
    """Reihenfolge der Punkte. „Ich“: Übersicht, Termine, Tagesplan, Abrechnung, Shop, Nachweise, Mitgliedschaft,
    Daten, Zugang (Spec 5.3); Abteilung und Verein: Übersicht, Personen, Mitgliedschaft (nur Verein),
    Veranstaltungen, Abrechnungen, Shop, Nachweise, Abteilungen, Einstellungen, Technik (Spec 5.4)."""

    OVERVIEW: Final = 0
    AGENDA: Final = 10
    DAY_PLAN: Final = 20
    CLAIMS: Final = 30
    MY_SHOP: Final = 35
    MY_ORDERS: Final = 36
    RECORDS: Final = 40
    MY_MEMBERSHIP: Final = 45
    DATA: Final = 50
    ACCESS: Final = 60
    PEOPLE: Final = 10
    MEMBERSHIP: Final = 15
    EVENTS: Final = 20
    BILLING: Final = 30
    SHOP: Final = 35
    COMPLIANCE: Final = 40
    DEPARTMENTS: Final = 50
    SETTINGS: Final = 60
    TECHNICAL: Final = 70


@dataclass
class Viewer:
    """Der Benutzer, für den Menüs entstehen, mit Zwischenspeicher (je Anfrage über ``request_viewer``): die Ämter
    (``people.rights.offices``, eine Abfrage) und was Fach-Apps über ``memo`` merken."""

    user: Any
    _memo: dict[str, Any] = field(default_factory=dict)

    def memo(self, key: str, compute: Callable[[], Any]) -> Any:
        if key not in self._memo:
            self._memo[key] = compute()
        return self._memo[key]

    @property
    def offices(self) -> rights.Offices:
        offices: rights.Offices = self.memo("offices", lambda: rights.offices(self.user))
        return offices


def request_viewer(request: HttpRequest) -> Viewer:
    """``Viewer`` des angemeldeten Benutzers, einmal je Anfrage: Bereiche, Menü, Umschalter und Views teilen sich die
    Ämter (``people.rights.offices``) und den Zwischenspeicher ``memo``."""
    cached: Viewer | None = getattr(request, "_portal_viewer", None)
    if cached is None:
        cached = Viewer(getattr(request, "user", None))
        request._portal_viewer = cached  # type: ignore[attr-defined]
    return cached


MenuProvider = Callable[[Area, Viewer], Iterable[tuple[int, Item]]]
_providers: list[MenuProvider] = []


def register_menu(provider: MenuProvider) -> None:
    """Fach-Apps steuern Punkte bei: ``provider(area, viewer)`` liefert ``(Slot, Item)`` für die Punkte, auf die der
    Benutzer in diesem Bereich (bezogen auf dessen Veranstalter) ein Recht hat."""
    if provider not in _providers:
        _providers.append(provider)


OVERVIEW_PAGE = "area_overview"


def viewer_areas(viewer: Viewer) -> list[Area]:
    """``areas_for`` einmal je ``Viewer`` (für Menü, Übersicht und „Zu tun“ derselben Anfrage)."""
    found: list[Area] = viewer.memo("areas", lambda: areas_for(viewer.user, viewer))
    return found


def core_items(area: Area, viewer: Viewer) -> Iterable[tuple[int, Item]]:
    """Übersicht und Zugang in „Ich“; in Abteilung und Verein die Übersicht des Bereichs (nur in eigenen Bereichen;
    ``menu`` lässt sie weg, wenn der Bereich sonst keine Punkte hat); im Verein unter „Technik“ Bausteine und
    technische Verwaltung (nur Vereinsadministratoren)."""
    if not area.is_personal and area.scope in {item.scope for item in viewer_areas(viewer)}:
        yield Slot.OVERVIEW, Item("Übersicht", "bi-house", OVERVIEW_PAGE, tile=False, args=(str(area.scope),))
    if area.is_personal:
        yield Slot.OVERVIEW, Item("Übersicht", "bi-house", "home", tile=False)
        if rights.person_of(viewer.user) is not None:
            yield (
                Slot.ACCESS,
                Item(
                    "Zugang",
                    "bi-shield-lock",
                    "security",
                    "Anmeldewege, Geräte und Benachrichtigungen.",
                    active=("email_change",),
                ),
            )
    elif area.kind == "club" and viewer.offices.club_admin:
        # Zugang zum Django-Admin (``is_staff``) folgt der Rolle.
        yield Slot.TECHNICAL, Item("Bausteine", "bi-grid-1x2", "components", tile=False, section="Technik")
        label = "Technische Verwaltung"
        yield Slot.TECHNICAL, Item(label, "bi-wrench-adjustable", "admin:index", tile=False, section="Technik")


register_menu(core_items)


def menu(area: Area, user: Any, viewer: Viewer | None = None) -> list[Item]:
    """Punkte des Bereichs, auf die der Benutzer ein Recht hat, in der Reihenfolge von ``Slot``. ``viewer``: für
    mehrere Menüs desselben Benutzers, damit die Ämter nur einmal geladen werden."""
    viewer = viewer or Viewer(user)
    entries = [entry for provider in _providers for entry in provider(area, viewer)]
    items = [item for _, item in sorted(entries, key=lambda entry: entry[0])]
    if not area.is_personal and all(item.url_name == OVERVIEW_PAGE for item in items):
        return []  # Ein Bereich ohne sichtbare Punkte erscheint nicht (Spec 5.4), auch nicht mit Übersicht.
    return items


# Umschalter


@dataclass(frozen=True)
class Choice:
    area: Area
    url: str  # erste Seite des Bereichs
    current: bool


def switcher(request: HttpRequest) -> list[Choice]:
    """Einträge des Umschalters; leer, wenn es nur einen Bereich gibt. „Ich“ führt zur Startseite, die anderen
    Bereiche zu ihrem ersten Menüpunkt; ein Bereich ohne Punkte fehlt (Spec 5.4)."""
    available = request_areas(request)
    if len(available) < 2:
        return []
    current = current_area(request)
    viewer = request_viewer(request)
    choices = []
    for area in available:
        if area.is_personal:
            choices.append(Choice(area, reverse("home"), area == current))
        elif items := menu(area, viewer.user, viewer):
            choices.append(Choice(area, items[0].url, area == current))
    return choices


# Filter „Abteilung“ im Verein (Spec 5.4)

FILTER_PARAM = "abteilung"
CLUB_LABEL = "Verein"


def organizer_label(department: Department | None) -> str:
    """Etikett eines Veranstalters in Listen des Vereins: „Verein“ bzw. der Name der Abteilung."""
    return CLUB_LABEL if department is None else department.name


@dataclass(frozen=True)
class FilterChoice:
    value: str  # „“ (alle), ``verein`` oder die ID der Abteilung
    label: str
    selected: bool


@dataclass(frozen=True)
class DepartmentFilter:
    """Filter „Abteilung“ einer Seite des Vereins: ``choices`` für die Auswahl (leer, wenn es nichts zu wählen gibt),
    ``shown`` die Veranstalter, deren Einträge die Seite zeigt (``None`` für den Verein)."""

    choices: tuple[FilterChoice, ...]
    selected: str
    shown: tuple[Department | None, ...]

    @property
    def department(self) -> Department | None:
        """Die gewählte Abteilung; ``None`` bei „Alle“ und „Verein“."""
        return self.shown[0] if self.selected not in ("", CLUB_SCOPE) and self.shown else None


def department_filter(
    request: HttpRequest, organizers: Iterable[Department | None], *, current: str | None = None
) -> DepartmentFilter | None:
    """Filter „Abteilung“ für Seiten im Bereich „Verein“; ``None`` in anderen Bereichen. ``organizers``: Veranstalter,
    auf die der Benutzer auf der Seite ein Recht hat (Verein als ``None``; deaktivierte Abteilungen nur, wo die Seite
    sie zeigt – sie heißen „(deaktiviert)“).

    Listen (ohne ``current``) zeigen standardmäßig alle Veranstalter und lesen den Parameter ``abteilung``
    (``verein`` für nur den Verein; ``veranstalter`` alter Adressen gilt auch); Unbekanntes zeigt alle. Seiten je
    Veranstalter geben mit ``current`` das Segment des gezeigten Veranstalters an (``area_scoped`` setzt es aus dem
    Filter) und bieten kein „Alle“."""
    if current_area(request).kind != "club":
        return None
    available = list(organizers)
    keyed = {CLUB_SCOPE if item is None else str(item.pk): item for item in available}
    if current is None:
        wanted = request.GET.get(FILTER_PARAM, "") or request.GET.get("veranstalter", "")
        selected = wanted if wanted in keyed else ""
        shown = tuple(available) if not selected else (keyed[selected],)
    else:
        selected = current
        shown = (keyed[current],) if current in keyed else ()
    choices: list[FilterChoice] = []
    if len(available) > 1:
        if current is None:
            choices.append(FilterChoice("", "Alle", not selected))
        for key, item in keyed.items():
            label = organizer_label(item) + (" (deaktiviert)" if item is not None and not item.is_active else "")
            choices.append(FilterChoice(key, label, key == selected))
    return DepartmentFilter(tuple(choices), selected, shown)
