"""Demo-Daten der Erklärungen und Nachweise (``manage.py seed_demo``), angemeldet in ``apps.py``.

Vorlagen: beim Verein „Ehrenkodex“ (Erklärung einmalig) und „Erweitertes Führungszeugnis“ (Vier-Augen-Prinzip), bei der
Leichtathletik „Erste-Hilfe-Kurs“ (Nachweis mit Anhang). Die Texte sind Platzhalter.

Stand danach: Ulf hat den Ehrenkodex abgegeben, sein Führungszeugnis ist von zwei Leitern bestätigt und sein
Erste-Hilfe-Nachweis (mit PDF) wartet auf die Prüfung. Anja ist zusätzlich Übungsleiterin der Leichtathletik (vergeben
von der Abteilungsleiterin), ihr Erste-Hilfe-Nachweis ist angenommen, der Rest offen. Bei Paula ist alles offen.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.files.base import ContentFile
from django.utils import timezone

from portal.club.models import Department
from portal.events.demo import pdf
from portal.people import services as people
from portal.people.models import Person, RoleKind

from . import catalog, declarations, proofs
from .models import Cycle, Feature, Kind, Template

# Nach den Abrechnungen (``billing.demo``, Phase 3): Die neue Rolle soll keine Stundensätze nach sich ziehen.
PHASE = 4

CODE_OF_CONDUCT = "Ehrenkodex"
POLICE_CERTIFICATE = "Erweitertes Führungszeugnis"
FIRST_AID = "Erste-Hilfe-Kurs"
TEXT = "Beispieltext – vom Verein zu ersetzen."


def create(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    athletics = departments["Leichtathletik"]
    vera, lena = persons["Vera"].user, persons["Lena"].user
    ulf, anja = persons["Ulf"], persons["Anja"]
    people.assign_role(anja, RoleKind.TRAINER, athletics, lena)

    conduct = _template(None, CODE_OF_CONDUCT, vera, kind=Kind.DECLARATION, cycle=Cycle.ONCE)
    police = _template(
        None,
        POLICE_CERTIFICATE,
        vera,
        kind=Kind.PROOF,
        feature=Feature.POLICE_CERTIFICATE,
        validity_months=60,
        four_eyes=True,
    )
    first_aid = _template(athletics, FIRST_AID, lena, kind=Kind.PROOF, validity_months=24, allows_attachment=True)

    today = timezone.localdate()
    declarations.give(ulf, conduct, ulf.user)

    note = proofs.submit(ulf, police, today - timedelta(days=40), None, ulf.user)
    for reviewer in (vera, lena):
        proofs.accept(note, reviewer, seen_on=today - timedelta(days=30), no_entry=True)

    certificate = ContentFile(pdf(["Teilnahmebescheinigung Erste-Hilfe-Kurs", TEXT]), name="erste-hilfe.pdf")
    proofs.submit(ulf, first_aid, today - timedelta(days=14), certificate, ulf.user)
    proofs.record(anja, first_aid, today - timedelta(days=90), None, lena)


def _template(department: Department | None, name: str, by: Any, **data: Any) -> Template:
    """Vorlage mit ihrer ersten Version."""
    template = catalog.create_template(department, {"name": name, "audience": ["trainers"], **data}, by)
    catalog.add_version(template, TEXT, True, by)
    return template
