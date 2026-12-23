"""Bereiche eines Benutzers: „Ich“, die Abteilungen mit Amt und der Verein (Spec 5.1), der aktuelle Bereich einer Seite
und das Menü je Bereich (Spec 5.3, 5.4).

Der Bereich einer Seite ergibt sich aus der Adresse: aus dem Veranstalter-Segment ``scope`` (``verein`` oder die ID
einer aktiven Abteilung), sonst aus einer kleinen Zuordnung von URL-Namen. Die Menüpunkte steuern die Fach-Apps über
``register_menu`` bei (in ``AppConfig.ready``) und prüfen ihre Rechte dort bezogen auf den Veranstalter des Bereichs,
über die einmal geladenen Ämter (``people.rights.offices``) nach denselben Regeln wie ihre Rechte-Funktionen (Test
``test_menu_matches_app_rights``); ``core`` kennt nur ``people.rights`` und ``club``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from django.http import HttpRequest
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
    query: str = ""  # Filter ohne „?“, z. B. „abteilung=3“
    section: str = ""  # Überschrift im Menü, z. B. „Technik“

    @property
    def url(self) -> str:
        url = reverse(self.url_name, args=self.args)
        return f"{url}?{self.query}" if self.query else url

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


def areas_for(user: Any) -> list[Area]:
    """Bereiche in der Reihenfolge des Umschalters: Ich, Abteilungen (Sortierung des Vereins), Verein. Eine Abteilung
    nur mit der Rolle Abteilungsleiter oder Abteilungsadministrator dort (auch für Vereinsleiter) und nur, solange sie
    aktiv ist (``people.rights.offices``). Ohne Person (anonym, inaktiv) keine. Feste Zahl Abfragen."""
    if rights.person_of(user) is None:
        return []
    found = rights.offices(user)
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
        "people:list",  # ohne Filter: alle Personen, also der Verein (bis die Seite ein Segment hat)
        "people:create",
        "people:import",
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


# Übergang, bis diese Seiten ein Segment haben: Menüziele, die den Bereich als Filter tragen. Andere Seiten
# filtern nach Veranstalter, ohne den Bereich zu wechseln (z. B. „Termine“).
FILTER_PAGES = frozenset({"people:list", "event_list", "event_create"})


def request_areas(request: HttpRequest) -> list[Area]:
    """``areas_for`` des angemeldeten Benutzers, einmal je Anfrage."""
    cached: list[Area] | None = getattr(request, "_portal_areas", None)
    if cached is None:
        cached = areas_for(getattr(request, "user", None))
        request._portal_areas = cached  # type: ignore[attr-defined]
    return cached


def current_area(request: HttpRequest) -> Area:
    """Bereich der aufgerufenen Seite: aus dem Segment ``scope``; sonst (Übergang, bis die Seiten ein Segment haben)
    auf ``FILTER_PAGES`` aus den Filtern ``veranstalter`` bzw. ``abteilung``, dann aus ``CLUB_PAGES`` bzw.
    ``DEPARTMENT_PAGES``; sonst „Ich“. Nur Bereiche, die der Benutzer hat; sonst „Ich“ ohne Fehler (die Rechte prüft
    die Seite)."""
    assigned: Area | None = getattr(request, "_portal_current_area", None)
    if assigned is not None:
        return assigned
    available = {area.scope: area for area in request_areas(request)}
    match = getattr(request, "resolver_match", None)
    if match is None:
        return PERSONAL
    wanted: list[str] = []
    scope = match.kwargs.get("scope")
    if isinstance(scope, str):
        wanted.append(scope)
    else:
        if match.view_name in FILTER_PAGES:
            wanted += [request.GET.get("veranstalter", ""), request.GET.get("abteilung", "")]
        if match.view_name in DEPARTMENT_PAGES:
            wanted += [str(match.kwargs.get("pk")), CLUB_SCOPE]
        elif match.view_name in CLUB_PAGES:
            wanted.append(CLUB_SCOPE)
    for key in wanted:
        if key and key in available:
            return available[key]
    return PERSONAL


def assign_area(request: HttpRequest, department: Department | None) -> None:
    """Prüfseiten zu einem einzelnen Eintrag (Nachweis, Abrechnung) tragen kein Segment; ihre View ordnet sie dem
    Veranstalter des Eintrags zu: der Abteilung, sonst dem Verein, sofern der Benutzer den Bereich hat."""
    available = {area.scope: area for area in request_areas(request)}
    for key in (CLUB_SCOPE if department is None else str(department.pk), CLUB_SCOPE):
        if key in available:
            request._portal_current_area = available[key]  # type: ignore[attr-defined]
            return


# Menü je Bereich


class Slot:
    """Reihenfolge der Punkte. „Ich“: Übersicht, Termine, Tagesplan, Abrechnung, Nachweise, Daten, Zugang (Spec 5.3);
    Abteilung und Verein: Übersicht, Personen, Veranstaltungen, Abrechnungen, Nachweise, Abteilungen, Einstellungen,
    Technik (Spec 5.4)."""

    OVERVIEW: Final = 0
    AGENDA: Final = 10
    DAY_PLAN: Final = 20
    CLAIMS: Final = 30
    RECORDS: Final = 40
    DATA: Final = 50
    ACCESS: Final = 60
    PEOPLE: Final = 10
    EVENTS: Final = 20
    BILLING: Final = 30
    COMPLIANCE: Final = 40
    DEPARTMENTS: Final = 50
    SETTINGS: Final = 60
    TECHNICAL: Final = 70


@dataclass
class Viewer:
    """Der Benutzer, für den ein Menü entsteht, mit Zwischenspeicher für dieses eine Menü: die Ämter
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


MenuProvider = Callable[[Area, Viewer], Iterable[tuple[int, Item]]]
_providers: list[MenuProvider] = []


def register_menu(provider: MenuProvider) -> None:
    """Fach-Apps steuern Punkte bei: ``provider(area, viewer)`` liefert ``(Slot, Item)`` für die Punkte, auf die der
    Benutzer in diesem Bereich (bezogen auf dessen Veranstalter) ein Recht hat."""
    if provider not in _providers:
        _providers.append(provider)


def core_items(area: Area, viewer: Viewer) -> Iterable[tuple[int, Item]]:
    """Übersicht und Zugang in „Ich“; im Verein unter „Technik“ Bausteine und technische Verwaltung (nur
    Vereinsadministratoren)."""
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
    return [item for _, item in sorted(entries, key=lambda entry: entry[0])]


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
    viewer = Viewer(getattr(request, "user", None))
    choices = []
    for area in available:
        if area.is_personal:
            choices.append(Choice(area, reverse("home"), area == current))
        elif items := menu(area, viewer.user, viewer):
            choices.append(Choice(area, items[0].url, area == current))
    return choices


def organizers_without_area(
    request: HttpRequest, organizers: list[tuple[Department | None, str]]
) -> list[tuple[Department | None, str]]:
    """Wechsler im Seitenkopf für Veranstalter, die der Umschalter nicht erreicht (Abteilungen ohne eigenes Amt, auch
    deaktivierte), bis der Verein dafür den Filter „Abteilung“ hat. ``organizers``: (Veranstalter, Segment) wie auf der
    Seite erlaubt. Ergebnis mit dem Verein davor; leer im Abteilungsbereich und wenn alle einen Bereich haben."""
    if current_area(request).kind == "department":
        return []
    own = {area.scope for area in request_areas(request) if area.kind == "department"}
    rest = [(department, scope) for department, scope in organizers if scope not in own]
    return rest if len(organizers) > 1 and any(scope != CLUB_SCOPE for _, scope in rest) else []
