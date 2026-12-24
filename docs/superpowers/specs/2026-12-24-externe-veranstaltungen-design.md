# Veranstaltungen externer Ausrichter – Entwurf

- Status: freigegeben
- Datum: 2026-12-24
- Größe: kleine Änderung (kurzer Entwurf)

## Ziel und Warum

Abteilungen sollen auch Veranstaltungen im Portal führen, die ein anderer Verein oder Verband ausrichtet (Turnier,
Wettkampf, Lehrgang). Die eigenen Mitglieder melden sich darüber an; wer betreut, hat alle Meldungen an einem Ort und
gibt sie mit dem vorhandenen Excel-Export der Teilnehmerliste an den Ausrichter weiter. Das ersetzt Meldungen per
Zuruf, Mail oder Messenger.

## Ziele

- An einer Veranstaltung lassen sich ein **Ausrichter** (Freitext) und ein **Link zur Veranstaltung** erfassen.
- Termine solcher Veranstaltungen sind in Listen und auf der Terminseite als extern erkennbar.
- Alles Übrige funktioniert unverändert: Sichtbarkeit, Rechte, Zielgruppen, Anmeldung mit Fristen, Höchstzahl,
  Warteliste und Angaben, Übungsleiter, Teilnehmerliste und Excel-Export, Kalender-Abo.

## Nicht-Ziele

- Keine eigene Meldeliste, kein Auswählen „wer wird gemeldet“, kein Vermerk „gemeldet am“ – der Excel-Export der
  Teilnehmerliste genügt.
- Keine eigene Meldefrist des Ausrichters; es gilt die Anmeldefrist am Termin.
- Keine Liste oder Pflegeseite der Ausrichter, kein Filter nach Ausrichter.
- Kein Zugang für den Ausrichter, keine Startgelder oder Abrechnung.

## Anti-Ziele

- Der Ausrichter wird kein zweiter „Veranstalter“: Veranstalter bleibt die eigene Abteilung bzw. der Verein
  (ADR 0008). An ihm hängen weiterhin alle Rechte und die Sichtbarkeit.

## Ansätze

- **A – Freitext an der Veranstaltung (gewählt):** zwei Felder an `Event`, keine neue Pflegeseite. Schreibweisen
  können auseinanderlaufen; später ohne Bruch zu B ausbaubar.
- **B – Liste der Ausrichter je Veranstalter:** einheitliche Namen und Filter, aber eine weitere Pflegeseite mit
  Rechten, Menü, Hilfe und Löschregeln. Lohnt erst bei vielen wiederkehrenden Ausrichtern.

Der Maintainer hat A gewählt.

## Entscheidungen

- Felder an `Event` (Migration, beide optional):
  - `host` – „Ausrichter“, Text bis 200 Zeichen, Hilfetext „Leer, wenn ihr selbst ausrichtet.“
  - `host_url` – „Link zur Veranstaltung“, URL, z. B. Ausschreibung oder Seite des Ausrichters.
- Eine Veranstaltung gilt als extern, wenn `host` nicht leer ist. `host_url` ohne `host` ist erlaubt und wird
  ebenfalls angezeigt.
- Anzeige:
  - Formular der Veranstaltung: beide Felder in einer Zeile, unter Ort und Link zum Ort.
  - Veranstaltungs- und Terminseite: Zeile „Ausrichter“ (mit Link, wenn `host_url` gesetzt) und bei nur `host_url`
    der Link „Zur Veranstaltung“.
  - Terminlisten („Termine“, Startseite, Tagesplan, Veranstaltungsliste): Badge `badge-ghost` „extern“ neben dem Titel.
  - Kalender-Abo: Ausrichter und Link in der Beschreibung des Termins.
- Excel-Export und Kopieren: entfallen laut den bestätigten Rulings im Plan (Export unverändert, keine
  Kopierfunktion vorhanden).

## Rahmen

- Vereinsneutral; Beispiele in Tests, Demodaten und Hilfe mit fiktiven Namen (z. B. „SV Nachbarstadt“).
- Demodaten: eine externe Veranstaltung der Leichtathletik mit Ausrichter und Link.
- Hilfe: Kapitel „Veranstaltungen“ und „Termine“ um den Ausrichter ergänzen, Screenshots neu.
- E2E: bestehende Abläufe grün, axe auf Veranstaltungs- und Terminseite mit Ausrichter.

## Dem Umsetzenden überlassen

Genaue Platzierung des Badges im Layout, Wortlaut im Kalender-Abo, Testaufteilung.
