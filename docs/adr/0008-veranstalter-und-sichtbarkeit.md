# 0008 – Veranstalter, Sichtbarkeit und keine Teilnahme an fremden Abteilungen

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Veranstaltungen gehören in einem Mehrspartenverein zu einer Abteilung oder zum Verein. Mitglieder sollen nur sehen, was
sie betrifft, auch in Vereinen mit vielen Abteilungen. Teilnehmerlisten enthalten personenbezogene Daten.

## Entscheidung

### Veranstalter

- **Veranstalter** ist `department` (Abteilung, leer = Verein) an `Event`, `EventType`, `EventFunction`,
  `TargetGroupTemplate` und `Closure`. Arten und Funktionen haben keine Startwerte.
- Rechte mit Veranstalterbezug stehen in `portal/people/rights.py` (`can_manage_events`, `can_configure_events`,
  `is_trainer_for`, `event_organizers`). Rollen Übungsleiter in inaktiven Abteilungen zählen nicht.
- Der Filter „Veranstalter“ erscheint, sobald mehr als ein Veranstalter sichtbar bzw. verwaltet wird, auch im
  Einspartenverein (Verein und Abteilung).
- Eine Abteilung lässt sich nur deaktivieren, wenn sie keine kommenden, nicht abgesagten Termine hat. Veranstaltungen
  inaktiver Abteilungen sehen nur Vereinsleiter und Vereinsadministratoren, auch vergangene Termine.

### Sichtbarkeit

Ein Benutzer sieht einen Termin, wenn für ihn oder eine vertretene Person am Tag des Termins (Ortszeit) gilt:

1. aktives Mitglied der veranstaltenden Abteilung,
2. bei Vereinsveranstaltungen aktives Vereinsmitglied,
3. eine Teilnahme am Termin mit Status angemeldet oder Warteliste (auch mit Funktion; abgemeldete zählen nicht),
4. Übungsleiter des Veranstalters.

Leiter und Administratoren sehen alle Termine ihrer Abteilungen, Vereinsleiter und Vereinsadministratoren alle. Am
Austrittstag ist eine Person noch aktiv. Außerhalb der Sicht: 404. Sichtbar ohne Recht: 403. Der einzige Weg zu
Terminlisten, Favoriten und Terminseiten ist `portal/events/visibility.py`.

### Keine Teilnahme an fremden Abteilungen

- Anmelden geht nur, wenn die Person den Termin selbst sieht (ohne Vertretung und Verwaltung).
- Ausnahmen tragen Leitung und Übungsleiter des Termins ein, nur für aktive Mitglieder der veranstaltenden Abteilung
  bzw. aktive Vereinsmitglieder. Die Suche braucht 3 Zeichen und zeigt höchstens 10 Treffer mit Name und Jahrgang.
- Für Mitglieder gibt es keine Liste aller Veranstaltungen des Vereins.

### Teilnehmerliste

Sie sehen Leitung und Administration des Veranstalters sowie Übungsleiter mit Funktion am Termin ab der Einteilung bis
14 Tage nach dem Termin. Vereinsleiter und Vereinsadministratoren sehen sie auch bei inaktiven Abteilungen.

### Löschen

Eine Veranstaltung mit Anmeldungen (nicht abgemeldet) oder bestätigten Stunden lässt sich nicht löschen. Die Termine
werden abgesagt. Unbestätigte Einteilungen von Übungsleitern zählen nicht.

## Konsequenzen

- ➕ Terminlisten bleiben auch in großen Vereinen übersichtlich.
- ➕ Niemand kommt über Veranstaltungen an Personen fremder Abteilungen.
- ➖ Wer sich abgemeldet hat und ausgetreten ist, sieht den Termin nicht mehr.
- ➖ Abteilungsübergreifende Angebote müssen Vereinsveranstaltungen sein.

## Verworfene Alternativen

- **Liste aller Veranstaltungen für Mitglieder:** zurückgestellt.
- **Zielgruppen, die andere Abteilungen einschließen:** Mitglieder nähmen an fremden Abteilungen teil.
