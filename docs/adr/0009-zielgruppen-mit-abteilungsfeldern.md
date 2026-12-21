# 0009 – Zielgruppen mit Abteilungsfeldern

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Veranstaltungen richten sich oft an einen Teil der Mitglieder. Das Portal darf keine sportartspezifischen Kriterien
mitbringen; die Abteilungen erfassen ihre eigenen Felder ([ADR 0003](0003-abteilungen-zeitraeume-und-felder.md)).

## Entscheidung

- **Grundkreis:** bei Abteilungsveranstaltungen die aktiven Mitglieder der Abteilung am Tag des Termins, bei
  Vereinsveranstaltungen die aktiven Vereinsmitglieder.
- Innerhalb einer Zielgruppe gelten alle Kriterien (UND), zwischen Zielgruppen genügt eine (ODER). Ohne Zielgruppe passt
  der ganze Grundkreis.
- **Kriterien:** Alter von–bis nach Jahrgang, Geschlecht, bei Abteilungen die aktiven Felder der Abteilung mit Art Zahl,
  Auswahl, Mehrfachauswahl oder Ja/Nein, beim Verein Mitgliedschaft in ausgewählten Abteilungen. Text- und
  Datumsfelder sind keine Kriterien.
- **Fehlender Wert** (Geburtsdatum, Geschlecht, Feldwert): „vielleicht passend“. Die Person darf sich anmelden.
- Ein deaktiviertes Feld zählt nicht. Gelöschte Auswahlwerte zählen nicht; bleibt kein gültiger Wert, wird das
  Kriterium ignoriert. Die Zielgruppe wird breiter, nicht leer.
- **Vorgabe/Empfehlung** je Veranstaltung. Bei Empfehlung wird die Teilnahme als außerhalb der Zielgruppe markiert.
- **Je Termin** eigene Zielgruppen als Kopie, nur durch Leitung und Administration. Ein Termin mit eigenen, aber leeren
  Zielgruppen hat den ganzen Grundkreis.
- **Vorlagen** je Veranstalter kopieren die Kriterien.
- Das Ergebnis wird bei jedem Aufruf berechnet (`portal/events/targeting.py`), für Listen gebündelt ohne Abfrage je
  Person.

## Konsequenzen

- ➕ Jede Abteilung steuert Zielgruppen mit ihren eigenen Feldern, ohne Code.
- ➕ Fehlende Angaben schließen niemanden aus.
- ➖ Fällt ein Feld oder Auswahlwert weg, kann die Zielgruppe unbeabsichtigt breiter werden.
- ➖ Vereinsveranstaltungen kennen nur Alter, Geschlecht und Abteilung.

## Verworfene Alternativen

- **Zielgruppe ohne gültige Auswahlwerte schließt alle aus:** still ausgeschlossene Mitglieder.
- **Ergebnisse speichern statt berechnen:** Änderungen an Personen, Mitgliedschaften und Feldern wirkten verspätet.
