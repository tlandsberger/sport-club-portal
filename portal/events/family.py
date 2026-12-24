"""Familie eines Benutzers (eigene und vertretene Personen, ``visibility.own_persons``) mit kurzen Namen
(``people.services.family_names``), einmal je Anfrage über den ``Viewer`` (``portal.core.areas``): für „Zu tun“ der
Fach-Apps (``portal.core.todo``)."""

from __future__ import annotations

from portal.core.areas import Viewer
from portal.people import services as people
from portal.people.models import Person

from . import visibility


def persons(viewer: Viewer) -> list[Person]:
    found: list[Person] = viewer.memo("family", lambda: visibility.own_persons(viewer.user))
    return found


def names(viewer: Viewer) -> dict[int, str]:
    found: dict[int, str] = viewer.memo("family_names", lambda: people.family_names(persons(viewer)))
    return found
