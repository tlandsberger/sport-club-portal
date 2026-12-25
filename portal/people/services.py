"""Personen, Mitgliedschaften, Rollen und Vertreter. Jede Änderung wird protokolliert (Bereich ``people``)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from portal.club.models import Department
from portal.club.services import is_multi_department
from portal.core import audit
from portal.core.models import Area

from .models import (
    CLUB_KINDS,
    DEPARTMENT_KINDS,
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.db.models import QuerySet
    from django.http import HttpRequest

    from portal.accounts.models import User

    AnyUser = User | AnonymousUser


ADULT_AGE = 18


class MembershipError(ValueError):
    """Eine Änderung ist fachlich nicht möglich; die Meldung ist für Benutzer gedacht."""


# Weitere Abschnitte von „Meine Daten“, die andere Apps anmelden; ``people`` kennt sie nicht.
MyDataSection = Callable[["HttpRequest", Person], "str | None"]
_my_data_sections: list[MyDataSection] = []


def register_my_data_section(func: MyDataSection) -> None:
    """Abschnitt anmelden (in ``AppConfig.ready``): ``func(request, person)`` liefert für die gewählte Person
    fertiges HTML (eigene Karte) oder ``None``. Doppeltes Anmelden zählt einmal."""
    if func not in _my_data_sections:
        _my_data_sections.append(func)


def my_data_sections(request: HttpRequest, person: Person) -> list[str]:
    return [html for func in list(_my_data_sections) if (html := func(request, person))]


def snapshot_my_data_sections() -> list[MyDataSection]:
    return list(_my_data_sections)


def restore_my_data_sections(sections: Iterable[MyDataSection]) -> None:
    _my_data_sections[:] = sections


# Hinweise, Aktionen und Filter an Personenliste und Personenseite, die andere Apps anmelden (in ``AppConfig.ready``);
# ``people`` kennt sie nicht. Rechte prüft die anmeldende App selbst.


@dataclass(frozen=True)
class PersonAction:
    """Eintrag im Menü „Weitere Aktionen“ der Personenseite; ``icon`` ist eine Bootstrap-Icons-Klasse (``bi-…``),
    ``danger`` färbt den Eintrag wie andere Lösch-Einträge, ``club_only``: Vereinsaktion, nicht im Bereich einer
    Abteilung (Spec 5.4)."""

    label: str
    url: str
    icon: str = ""
    danger: bool = False
    club_only: bool = False


# ``func(person_ids, detail, user)`` → Hinweise je Person für den betrachtenden Benutzer: kurz für die Liste
# (``detail=False``, die Liste zeigt den ersten als Badge), ausführlich für die Personenseite. Feste Zahl Abfragen,
# egal wie viele Personen.
PersonNotes = Callable[[list[int], bool, "AnyUser | None"], dict[int, list[str]]]
# ``func(request, person)`` → Einträge für das Menü „Weitere Aktionen“ der Personenseite
PersonActions = Callable[["HttpRequest", Person], list[PersonAction]]
# ``func(persons)`` → die Personen aus ``persons``, auf die der Filter passt
PersonFilter = Callable[["QuerySet[Person]"], "QuerySet[Person]"]

_person_notes: list[PersonNotes] = []
_person_actions: list[PersonActions] = []
_person_filters: dict[str, tuple[str, PersonFilter]] = {}


def register_person_notes(func: PersonNotes) -> None:
    """Hinweise anmelden; doppeltes Anmelden zählt einmal."""
    if func not in _person_notes:
        _person_notes.append(func)


def person_notes(
    person_ids: Iterable[int], *, detail: bool = False, user: AnyUser | None = None
) -> dict[int, list[str]]:
    """Hinweise je Person aus allen angemeldeten Quellen (in Anmeldereihenfolge) für ``user``; Personen ohne Hinweis
    fehlen."""
    ids = list(person_ids)
    result: dict[int, list[str]] = {}
    if not ids:
        return result
    for func in list(_person_notes):
        for person_id, notes in func(ids, detail, user).items():
            if notes:
                result.setdefault(person_id, []).extend(notes)
    return result


def register_person_actions(func: PersonActions) -> None:
    """Aktionen anmelden; doppeltes Anmelden zählt einmal."""
    if func not in _person_actions:
        _person_actions.append(func)


def person_actions(request: HttpRequest, person: Person) -> list[PersonAction]:
    return [action for func in list(_person_actions) for action in func(request, person)]


# ``func(request, person)`` → fertiges HTML eines weiteren Abschnitts der Personenseite (eigene Karte) oder ``None``
PersonSection = Callable[["HttpRequest", Person], "str | None"]
_person_sections: list[PersonSection] = []


def register_person_section(func: PersonSection) -> None:
    """Abschnitt der Personenseite anmelden (nach „Mitgliedschaft“); doppeltes Anmelden zählt einmal. Rechte und
    Bereich prüft die anmeldende App selbst."""
    if func not in _person_sections:
        _person_sections.append(func)


def person_sections(request: HttpRequest, person: Person) -> list[str]:
    return [html for func in list(_person_sections) if (html := func(request, person))]


def snapshot_person_sections() -> list[PersonSection]:
    return list(_person_sections)


def restore_person_sections(sections: Iterable[PersonSection]) -> None:
    _person_sections[:] = sections


def register_person_filter(key: str, label: str, func: PersonFilter) -> None:
    """Filter der Personenliste anmelden: Kästchen ``label``, GET-Parameter ``key``. Gleicher Schlüssel ersetzt."""
    _person_filters[key] = (label, func)


def person_filters() -> list[tuple[str, str, PersonFilter]]:
    return [(key, label, func) for key, (label, func) in _person_filters.items()]


def snapshot_person_hooks() -> tuple[list[PersonNotes], list[PersonActions], dict[str, tuple[str, PersonFilter]]]:
    return list(_person_notes), list(_person_actions), dict(_person_filters)


def restore_person_hooks(
    saved: tuple[list[PersonNotes], list[PersonActions], dict[str, tuple[str, PersonFilter]]],
) -> None:
    notes, actions, filters = saved
    _person_notes[:] = notes
    _person_actions[:] = actions
    _person_filters.clear()
    _person_filters.update(filters)


# Änderungen an Mitgliedschaften, auf die andere Apps reagieren; ``people`` kennt sie nicht.
# ``func(membership, old_left_on, new_left_on, by, *, kind)`` mit ``kind`` „join“, „leave“, „change“ oder „undo“.
# Bei „join“ ist ``old_left_on`` immer leer (neue Zeit, auch beim Wiedereintritt). Gemeldet wird nur die direkt
# geänderte Mitgliedschaft, nicht die Abteilungen, die ein Vereinsaustritt mitändert.
MembershipChange = Callable[..., None]
_membership_changes: list[MembershipChange] = []


def register_membership_change(func: MembershipChange) -> None:
    """Anmelden (in ``AppConfig.ready``); aufgerufen in der Transaktion der Änderung. Doppeltes Anmelden zählt
    einmal."""
    if func not in _membership_changes:
        _membership_changes.append(func)


def snapshot_membership_changes() -> list[MembershipChange]:
    return list(_membership_changes)


def restore_membership_changes(funcs: Iterable[MembershipChange]) -> None:
    _membership_changes[:] = funcs


def _changed(
    membership: ClubMembership | DepartmentMembership,
    old_left_on: date | None,
    by: User | None,
    kind: str,
) -> None:
    for func in list(_membership_changes):
        func(membership, old_left_on, membership.left_on, by, kind=kind)


def _fmt(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _log(action: str, text: str, person: Person, by: User | None, changes: dict[str, Any] | None = None) -> None:
    audit.log(Area.PEOPLE, action, text, actor=by, person_id=person.pk, changes=changes)


# Personen


def _how(how: str) -> str:
    return f" ({how})" if how else ""


def create_person(data: dict[str, Any], by: User | None, *, how: str = "") -> Person:
    fields = (*Person.CORE_FIELDS, *Person.CONTACT_FIELDS)
    with transaction.atomic():
        person = Person.objects.create(**{k: v for k, v in data.items() if k in fields})
        changes = audit.diff({}, audit.snapshot(person, fields), audit.labels_for(Person, fields))
        _log("person_create", f"Person „{person}“ angelegt{_how(how)}", person, by, changes)
    return person


def update_person(
    person: Person, data: dict[str, Any], by: User | None, *, fields: tuple[str, ...], how: str = ""
) -> Person:
    """Rumpf- und Kontaktdaten ändern; ``fields`` nennt, welche Felder aus ``data`` übernommen werden dürfen (nur
    ``Person.CORE_FIELDS`` und ``Person.CONTACT_FIELDS``, sonst ``ValueError``)."""
    allowed = {*Person.CORE_FIELDS, *Person.CONTACT_FIELDS}
    if unknown := [name for name in fields if name not in allowed]:
        raise ValueError(f"Diese Felder lassen sich hier nicht ändern: {', '.join(unknown)}")
    names = [name for name in fields if name in data]
    with transaction.atomic():
        before = audit.snapshot(person, names)
        for name in names:
            setattr(person, name, data[name])
        person.save()
        changes = audit.diff(before, audit.snapshot(person, names), audit.labels_for(Person, names))
        if changes:
            _log("person_update", f"Person „{person}“ geändert{_how(how)}", person, by, changes)
    return person


def find_duplicates(first_name: str, last_name: str, birth_date: date | None) -> list[Person]:
    if birth_date is None:
        return []
    return list(
        Person.objects.filter(
            first_name__iexact=first_name.strip(), last_name__iexact=last_name.strip(), birth_date=birth_date
        )
    )


# Vereinsmitgliedschaft


def join_club(
    person: Person, joined_on: date, by: User | None, *, member_number: str | None = None, how: str = ""
) -> ClubMembership:
    number = (member_number or "").strip() or None
    with transaction.atomic():
        membership = ClubMembership.objects.filter(person=person).first()
        fields = ["joined_on", "left_on"]
        before = audit.snapshot(membership, fields) if membership is not None else None
        if membership is not None:
            if membership.left_on is None or membership.left_on >= joined_on:
                raise MembershipError(
                    f"{person} ist bereits Vereinsmitglied; der neue Eintritt am {_fmt(joined_on)} "
                    "überschneidet sich mit der bestehenden Mitgliedschaft."
                )
            membership.joined_on = joined_on
            membership.left_on = None
        else:
            membership = ClubMembership(person=person, joined_on=joined_on)
        if number:
            if ClubMembership.objects.filter(member_number=number).exclude(pk=membership.pk).exists():
                raise MembershipError(f"Die Mitgliedsnummer {number} ist schon vergeben.")
            membership.member_number = number
        membership.save()
        # Wiedereintritt: Eintritt und Austritt der früheren Zeit werden überschrieben, das Protokoll behält sie.
        changes = (
            audit.diff(before, audit.snapshot(membership, fields), audit.labels_for(ClubMembership, fields))
            if before is not None
            else None
        )
        text = f"{person} ist am {_fmt(joined_on)} in den Verein eingetreten{_how(how)}"
        _log("club_join", text, person, by, changes)
        _changed(membership, None, by, "join")
    return membership


def set_member_number(person: Person, member_number: str | None, by: User | None, *, how: str = "") -> ClubMembership:
    """Mitgliedsnummer setzen oder (leer) entfernen."""
    number = (member_number or "").strip() or None
    membership = ClubMembership.objects.filter(person=person).first()
    if membership is None:
        raise MembershipError(f"{person} ist kein Vereinsmitglied.")
    if number and ClubMembership.objects.filter(member_number=number).exclude(pk=membership.pk).exists():
        raise MembershipError(f"Die Mitgliedsnummer {number} ist schon vergeben.")
    with transaction.atomic():
        before = audit.snapshot(membership, ["member_number"])
        membership.member_number = number
        membership.save()
        changes = audit.diff(
            before, audit.snapshot(membership, ["member_number"]), audit.labels_for(ClubMembership, ["member_number"])
        )
        if changes:
            _log("club_number", f"Mitgliedsnummer von {person} geändert{_how(how)}", person, by, changes)
    return membership


def leave_club(person: Person, left_on: date, by: User | None) -> None:
    membership = ClubMembership.objects.filter(person=person).first()
    if membership is None:
        raise MembershipError(f"{person} ist kein Vereinsmitglied.")
    if membership.left_on is not None:
        raise MembershipError(f"{person} ist bereits am {_fmt(membership.left_on)} aus dem Verein ausgetreten.")
    if left_on < membership.joined_on:
        raise MembershipError(f"Der Austritt darf nicht vor dem Eintritt ({_fmt(membership.joined_on)}) liegen.")
    open_periods = person.department_memberships.filter(Q(left_on__isnull=True) | Q(left_on__gt=left_on))
    if open_periods.filter(joined_on__gt=left_on).exists():
        raise MembershipError("Der Austritt liegt vor dem Eintritt in eine Abteilung.")
    with transaction.atomic():
        membership.left_on = left_on
        membership.save()
        for period in open_periods:
            period.left_on = left_on
            period.save()
        _log("club_leave", f"{person} ist am {_fmt(left_on)} aus dem Verein ausgetreten", person, by)
        # Am Austrittstag ist die Person noch Mitglied. Liegt der Austritt schon zurück, enden die Abteilungsrollen
        # sofort, sonst nimmt sie der tägliche Job ``remove_roles_after_leaving`` am Tag nach dem Austritt.
        if left_on < timezone.localdate():
            for role in person.role_assignments.filter(department__isnull=False):
                remove_role(role, by)
        _changed(membership, None, by, "leave")


def remove_roles_after_leaving(today: date | None = None) -> int:
    """Täglicher Job: Abteilungsrollen von Personen entziehen, deren Vereinsaustritt vor ``today`` liegt (also am Tag
    nach dem Austritt). Nur Rollen, die es am Austrittstag schon gab: Rollen, die ehemalige Mitglieder danach bekommen
    (z. B. als externe Übungsleiter), bleiben. Protokolliert ohne handelnde Person („automatisch“); liefert die Zahl
    der entzogenen Rollen."""
    day = today or timezone.localdate()
    roles = RoleAssignment.objects.filter(
        department__isnull=False,
        person__club_membership__left_on__isnull=False,
        person__club_membership__left_on__lt=day,
        created_at__date__lte=F("person__club_membership__left_on"),
    ).select_related("person", "department")
    count = 0
    for role in roles:
        remove_role(role, None, how="automatisch nach Vereinsaustritt")
        count += 1
    return count


def remove_roles_after_leaving_job() -> None:
    """Für den Zeitplaner (``register_daily``)."""
    remove_roles_after_leaving()


# Abteilungsmitgliedschaft


def join_department(
    person: Person, department: Department, joined_on: date, by: User | None, *, how: str = ""
) -> DepartmentMembership:
    club = ClubMembership.objects.filter(person=person).first()
    if club is None or (club.left_on is not None and joined_on > club.left_on):
        raise MembershipError(f"{person} muss Vereinsmitglied sein, um einer Abteilung beizutreten.")
    if joined_on < club.joined_on:
        raise MembershipError(
            f"Der Abteilungseintritt am {_fmt(joined_on)} liegt vor dem Vereinseintritt ({_fmt(club.joined_on)})."
        )
    with transaction.atomic():
        clash = (
            DepartmentMembership.objects.filter(person=person, department=department)
            .filter(Q(left_on__isnull=True) | Q(left_on__gte=joined_on))
            .first()
        )
        if clash is not None:
            until = _fmt(clash.left_on) if clash.left_on else "heute offen"
            raise MembershipError(
                f"Die Mitgliedschaft in {department} ab {_fmt(joined_on)} überschneidet sich mit der Zeit "
                f"vom {_fmt(clash.joined_on)} bis {until}."
            )
        membership = DepartmentMembership.objects.create(
            person=person, department=department, joined_on=joined_on, left_on=club.left_on
        )
        DepartmentProfile.objects.get_or_create(person=person, department=department)
        _log("department_join", f"{person} ist am {_fmt(joined_on)} in {department} eingetreten{_how(how)}", person, by)
        _changed(membership, None, by, "join")
    return membership


def leave_department(membership: DepartmentMembership, left_on: date, by: User | None) -> None:
    if membership.left_on is not None:
        raise MembershipError(f"Die Mitgliedschaft in {membership.department} ist bereits beendet.")
    club = ClubMembership.objects.filter(person=membership.person).first()
    if club is not None and club.left_on is not None and left_on > club.left_on:
        raise MembershipError(f"Der Austritt darf nicht nach dem Vereinsaustritt ({_fmt(club.left_on)}) liegen.")
    if left_on < membership.joined_on:
        raise MembershipError(f"Der Austritt darf nicht vor dem Eintritt ({_fmt(membership.joined_on)}) liegen.")
    with transaction.atomic():
        membership.left_on = left_on
        membership.save()
        _log(
            "department_leave",
            f"{membership.person} ist am {_fmt(left_on)} aus {membership.department} ausgetreten",
            membership.person,
            by,
        )
        _changed(membership, None, by, "leave")


# Austritt ändern und zurücknehmen


def _remove_department_roles_if_past(person: Person, left_on: date, by: User | None) -> None:
    """Wie ``leave_club``: Liegt der Vereinsaustritt schon zurück, enden die Abteilungsrollen sofort; sonst nimmt sie
    der tägliche Job ``remove_roles_after_leaving`` am Tag nach dem Austritt."""
    if left_on < timezone.localdate():
        for role in person.role_assignments.filter(department__isnull=False):
            remove_role(role, by)


def change_left_on(membership: ClubMembership | DepartmentMembership, left_on: date, by: User | None) -> None:
    """Datum eines erklärten Austritts ändern (protokolliert), mit denselben Prüfungen wie ``leave_club`` bzw.
    ``leave_department``. Verein: Abteilungen, die später enden würden, enden mit dem neuen Datum; liegt es schon
    zurück, enden die Abteilungsrollen sofort (wie ``leave_club``). Ein späteres Datum verlängert keine Abteilung und
    bringt schon entzogene Rollen nicht zurück."""
    with transaction.atomic():
        if isinstance(membership, ClubMembership):
            _change_club_left_on(membership, left_on, by)
        else:
            _change_department_left_on(membership, left_on, by)


def _change_club_left_on(membership: ClubMembership, left_on: date, by: User | None) -> None:
    person = membership.person
    old = membership.left_on
    if old is None:
        raise MembershipError(f"{person} ist nicht aus dem Verein ausgetreten.")
    if left_on < membership.joined_on:
        raise MembershipError(f"Der Austritt darf nicht vor dem Eintritt ({_fmt(membership.joined_on)}) liegen.")
    later = person.department_memberships.filter(Q(left_on__isnull=True) | Q(left_on__gt=left_on))
    if later.filter(joined_on__gt=left_on).exists():
        raise MembershipError("Der Austritt liegt vor dem Eintritt in eine Abteilung.")
    if left_on == old:
        return
    membership.left_on = left_on
    membership.save()
    for period in later:
        period.left_on = left_on
        period.save()
    _log(
        "club_left_on_change",
        f"Vereinsaustritt von {person} vom {_fmt(old)} auf den {_fmt(left_on)} geändert",
        person,
        by,
    )
    _remove_department_roles_if_past(person, left_on, by)
    _changed(membership, old, by, "change")


def _change_department_left_on(membership: DepartmentMembership, left_on: date, by: User | None) -> None:
    old = membership.left_on
    if old is None:
        raise MembershipError(f"{membership.person} ist nicht aus {membership.department} ausgetreten.")
    club = ClubMembership.objects.filter(person=membership.person).first()
    if club is not None and club.left_on is not None and left_on > club.left_on:
        raise MembershipError(f"Der Austritt darf nicht nach dem Vereinsaustritt ({_fmt(club.left_on)}) liegen.")
    if left_on < membership.joined_on:
        raise MembershipError(f"Der Austritt darf nicht vor dem Eintritt ({_fmt(membership.joined_on)}) liegen.")
    _check_no_later_period(membership, left_on)
    if left_on == old:
        return
    membership.left_on = left_on
    membership.save()
    _log(
        "department_left_on_change",
        f"Austritt von {membership.person} aus {membership.department} vom {_fmt(old)} auf den {_fmt(left_on)} "
        "geändert",
        membership.person,
        by,
    )
    _changed(membership, old, by, "change")


def _check_no_later_period(membership: DepartmentMembership, left_on: date | None) -> None:
    """Eine spätere Zeit in derselben Abteilung darf sich mit dem verlängerten Zeitraum nicht überschneiden."""
    later = DepartmentMembership.objects.filter(
        person=membership.person, department=membership.department, joined_on__gt=membership.joined_on
    ).exclude(pk=membership.pk)
    if left_on is not None:
        later = later.filter(joined_on__lte=left_on)
    clash = later.order_by("joined_on").first()
    if clash is not None:
        raise MembershipError(
            f"Die Mitgliedschaft in {membership.department} überschneidet sich dann mit der Zeit ab "
            f"{_fmt(clash.joined_on)}."
        )


def undo_leave(membership: ClubMembership | DepartmentMembership, by: User | None) -> None:
    """Erklärten Austritt zurücknehmen (protokolliert), nur bis zum Austrittsdatum: Bis dahin hat der tägliche Job
    keine Rollen entzogen, es gibt also nichts zurückzugeben. Verein: Die Mitgliedschaft läuft wieder offen; die
    Abteilungen stellt der Aufrufer gezielt wieder her. Abteilung: Sie endet wieder mit dem Verein (offen, solange
    die Person nicht aus dem Verein austritt)."""
    old = membership.left_on
    if old is None:
        where = "dem Verein" if isinstance(membership, ClubMembership) else str(membership.department)
        raise MembershipError(f"{membership.person} ist nicht aus {where} ausgetreten.")
    if old < timezone.localdate():
        raise MembershipError(
            f"Ein Austritt lässt sich nur bis zum Austrittsdatum ({_fmt(old)}) zurücknehmen; danach trägt der Verein "
            "einen neuen Eintritt ein."
        )
    person = membership.person
    with transaction.atomic():
        if isinstance(membership, ClubMembership):
            membership.left_on = None
            membership.save()
            _log("club_leave_undo", f"Vereinsaustritt von {person} zum {_fmt(old)} zurückgenommen", person, by)
            _changed(membership, old, by, "undo")
            return
        club = ClubMembership.objects.filter(person=person).first()
        until = club.left_on if club is not None else None
        _check_no_later_period(membership, until)
        membership.left_on = until
        membership.save()
        _log(
            "department_leave_undo",
            f"Austritt von {person} aus {membership.department} zum {_fmt(old)} zurückgenommen",
            person,
            by,
        )
        _changed(membership, old, by, "undo")


def family_of(own: Person) -> list[Person]:
    """Die eigene Person (zuerst) und die vertretenen Personen nach Nachname und Vorname: eine Reihenfolge für
    „Meine Daten“, „Termine“ und „Zu tun“ (``events.visibility.own_persons``)."""
    represented = (
        Person.objects.filter(representatives__representative=own)
        .exclude(pk=own.pk)
        .distinct()
        .order_by("last_name", "first_name", "pk")
    )
    return [own, *represented]


def family_names(persons: Iterable[Person]) -> dict[int, str]:
    """Kurze Namen der Personen einer Familie (eigene und vertretene Personen) je ID für Reiter, Zeilen, Knöpfe und
    Meldungen: der Vorname; bei gleichem Vornamen in der Familie Vor- und Nachname; ohne Namen „Person“."""
    found = list(persons)
    counts: dict[str, int] = {}
    for person in found:
        counts[person.first_name] = counts.get(person.first_name, 0) + 1
    names = {}
    for person in found:
        short = person.first_name if person.first_name and counts[person.first_name] == 1 else person.display_name
        names[person.pk] = short or "Person"
    return names


def person_departments(person: Person, on: date | None = None) -> list[Department]:
    day = on or timezone.localdate()
    rows = (
        person.department_memberships.filter(joined_on__lte=day)
        .filter(Q(left_on__isnull=True) | Q(left_on__gte=day))
        .select_related("department")
    )
    found: list[Department] = []
    for row in rows:
        if row.department not in found:
            found.append(row.department)
    return found


# Rollen


def _sync_staff(person: Person, *, grant: bool) -> None:
    """Vereinsadministratoren haben Zugang zur technischen Verwaltung. Abgefragt wird frisch aus der Datenbank, weil
    ``person.user`` veraltet sein kann (z. B. Benutzer erst nach dem Laden der Person angelegt)."""
    from django.contrib.auth import get_user_model

    if not grant and person.role_assignments.filter(kind=RoleKind.CLUB_ADMIN).exists():
        return
    get_user_model().objects.filter(person=person).update(is_staff=grant, is_superuser=grant)


def sync_staff(person: Person) -> None:
    """Zugang zur technischen Verwaltung (``is_staff``/``is_superuser``) an die Rolle Vereinsadministrator angleichen,
    z. B. nachdem die technische Verwaltung Rollen an den Services vorbei geändert hat."""
    _sync_staff(person, grant=person.role_assignments.filter(kind=RoleKind.CLUB_ADMIN).exists())


def assign_role(
    person: Person,
    kind: str,
    department: Department | None,
    by: User | None,
    *,
    allows_self_approval: bool = False,
) -> RoleAssignment:
    kind = RoleKind(kind)
    if kind == RoleKind.GUEST:
        raise MembershipError("Die Rolle Gast entsteht nur beim Eintragen eines Gastes.")
    if kind in CLUB_KINDS and department is not None:
        raise MembershipError(f"Die Rolle {kind.label} gilt für den ganzen Verein, nicht für eine Abteilung.")
    if kind in DEPARTMENT_KINDS and department is None:
        raise MembershipError(f"Die Rolle {kind.label} braucht eine Abteilung.")
    if allows_self_approval and kind != RoleKind.DEPARTMENT_HEAD:
        raise MembershipError("Eigene Abrechnungen freigeben darf nur ein Abteilungsleiter.")
    if RoleAssignment.objects.filter(person=person, kind=kind, department=department).exists():
        raise MembershipError(f"{person} hat die Rolle {_label(kind, department)} schon.")
    with transaction.atomic():
        role = RoleAssignment.objects.create(
            person=person, kind=kind, department=department, allows_self_approval=allows_self_approval
        )
        if kind == RoleKind.CLUB_ADMIN:
            _sync_staff(person, grant=True)
        _log("role_assign", f"{person}: Rolle {_label(kind, department)} vergeben", person, by)
    return role


def assign_guest_role(
    person: Person, department: Department | None, by: User | None, *, how: str = ""
) -> RoleAssignment:
    """Rolle Gast beim Veranstalter (Abteilung, leer = Verein); nur für ``portal.events.guests``. Besteht sie schon,
    bleibt sie."""
    existing = RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST, department=department).first()
    if existing is not None:
        return existing
    with transaction.atomic():
        role = RoleAssignment.objects.create(person=person, kind=RoleKind.GUEST, department=department)
        label = _label(RoleKind.GUEST, department)
        _log("role_assign", f"{person}: Rolle {label} vergeben{_how(how)}", person, by)
    return role


def remove_role(assignment: RoleAssignment, by: User | None, *, how: str = "") -> None:
    person = assignment.person
    kind = RoleKind(assignment.kind)
    label = _label(kind, assignment.department)
    with transaction.atomic():
        assignment.delete()
        if kind == RoleKind.CLUB_ADMIN:
            _sync_staff(person, grant=False)
        _log("role_remove", f"{person}: Rolle {label} entzogen{_how(how)}", person, by)


def _label(kind: RoleKind, department: Department | None, *, with_department: bool = True) -> str:
    if department is not None and with_department:
        return f"{kind.label} ({department})"
    return str(kind.label)


def _role_in_scope(role: RoleAssignment, departments: Collection[int] | None) -> bool:
    """Rollen ohne Abteilung sind immer sichtbar, Abteilungsrollen nur in ``departments`` (``None`` = alle)."""
    return departments is None or role.department_id is None or role.department_id in departments


def role_labels(person: Person, departments: Collection[int] | None = None) -> list[str]:
    """Rollen der Person als Text; mit ``departments`` (IDs) nur Abteilungsrollen dieser Abteilungen."""
    multi = is_multi_department()
    return [
        _label(RoleKind(role.kind), role.department, with_department=multi)
        for role in person.role_assignments.select_related("department")
        if _role_in_scope(role, departments)
    ]


def active_members(*, clubwide: bool, departments: Collection[int] | None = None, on: date | None = None) -> Any:
    """IDs (als Unterabfrage) der heute aktiven Vereinsmitglieder bzw. Abteilungsmitglieder (irgendeiner Abteilung
    bzw. einer aus ``departments``)."""
    day = on or timezone.localdate()
    if clubwide:
        rows: Any = ClubMembership.objects.all()
    else:
        rows = DepartmentMembership.objects.all()
        if departments is not None:
            rows = rows.filter(department__in=departments)
    return rows.filter(joined_on__lte=day).filter(Q(left_on__isnull=True) | Q(left_on__gte=day)).values("person_id")


def person_rows(
    persons: Iterable[Person],
    departments: Collection[int] | None = None,
    on: date | None = None,
    *,
    unrestricted: Collection[int] = (),
) -> list[dict[str, Any]]:
    """Für Listen: je Person Rollen (wie ``role_labels``) und aktive Abteilungen, mit wenigen Abfragen. Mit
    ``departments`` (IDs) nur Abteilungsrollen und Abteilungen daraus, außer bei Personen aus ``unrestricted``
    (IDs, z. B. die eigene und vertretene Personen; wie ``rights.visible_departments``). ``persons`` sollte
    ``role_assignments__department`` und ``department_memberships__department`` vorab laden."""
    day = on or timezone.localdate()
    multi = is_multi_department()
    rows: list[dict[str, Any]] = []
    for person in persons:
        scope = None if person.pk in unrestricted else departments
        roles = [
            _label(RoleKind(role.kind), role.department, with_department=multi)
            for role in person.role_assignments.all()
            if _role_in_scope(role, scope)
        ]
        active: list[Department] = []
        for period in person.department_memberships.all():
            in_scope = scope is None or period.department_id in scope
            if in_scope and period.is_active(day) and period.department not in active:
                active.append(period.department)
        rows.append({"person": person, "roles": roles, "departments": active})
    return rows


# Vertreter


def is_adult(person: Person, on: date | None = None) -> bool:
    """Hat die Person den 18. Geburtstag erreicht? Ohne Geburtsdatum: ``False``."""
    born = person.birth_date
    if born is None:
        return False
    day = on or timezone.localdate()
    return (day.year - born.year - ((day.month, day.day) < (born.month, born.day))) >= ADULT_AGE


def link_representative(representative: Person, represented: Person, by: User | None) -> Representation:
    """Vertreter verknüpfen; vertreten werden vorerst nur Minderjährige (Geburtsdatum nötig)."""
    if representative.pk == represented.pk:
        raise MembershipError("Eine Person kann sich nicht selbst vertreten.")
    if represented.birth_date is None:
        raise MembershipError("Für eine Vertretung braucht die Person ein Geburtsdatum.")
    if is_adult(represented):
        raise MembershipError(f"{represented} ist volljährig; Volljährige können nicht vertreten werden.")
    if Representation.objects.filter(representative=representative, represented=represented).exists():
        raise MembershipError(f"{representative} vertritt {represented} bereits.")
    with transaction.atomic():
        rep = Representation.objects.create(representative=representative, represented=represented)
        _log("representative_link", f"{representative} wird Vertreter von {represented}", represented, by)
        _log("representative_link", f"{representative} wird Vertreter von {represented}", representative, by)
    return rep


def unlink_representative(rep: Representation, by: User | None, *, how: str = "") -> None:
    representative, represented = rep.representative, rep.represented
    text = f"{representative} ist nicht mehr Vertreter von {represented}{_how(how)}"
    with transaction.atomic():
        rep.delete()
        _log("representative_unlink", text, represented, by)
        _log("representative_unlink", text, representative, by)


def _active_user(person: Person) -> User | None:
    user: User | None = getattr(person, "user", None)
    return user if user is not None and getattr(user, "is_active", True) else None


def recipients(person: Person) -> list[User]:
    """Eigener aktiver Benutzer, sonst die aktiven Benutzer der Vertreter."""
    own = _active_user(person)
    if own is not None:
        return [own]
    users: Iterable[User | None] = (
        _active_user(rep.representative) for rep in person.representatives.select_related("representative")
    )
    return [user for user in users if user is not None]


def recipients_of(persons: QuerySet[Person]) -> list[User]:
    """``recipients`` für viele Personen zugleich, jeder Benutzer einmal, mit einer Abfrage."""
    from django.contrib.auth import get_user_model

    ids = persons.order_by().values("pk")
    without_user = Person.objects.filter(pk__in=ids).exclude(user__is_active=True)
    representatives = Representation.objects.filter(represented__in=without_user).values("representative_id")
    users = get_user_model().objects.filter(Q(person_id__in=ids) | Q(person_id__in=representatives), is_active=True)
    return list(users.order_by("pk"))
