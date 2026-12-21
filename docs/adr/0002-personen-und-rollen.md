# 0002 – Personen und Rollen

- Status: angenommen; „Erster Zugang“ ersetzt durch [0007](0007-einrichtung-und-mail-versand-im-portal.md)
- Datum: 2026-12-21

## Kontext

Benutzer, Mitglieder und Gäste getrennt zu führen und m:n zu verknüpfen, passt für eine einzelne Abteilung. Im ganzen
Verein kann dieselbe Person Mitglied in mehreren Abteilungen, Übungsleiter, Leiter und Elternteil sein, ohne sich anzumelden
oder mit mehreren Zugängen. Außerdem sollen externe Übungsleiter ohne Mitgliedschaft möglich sein.

## Entscheidung

- **Person als Basis.** `people.Person` trägt die Rumpfdaten: Vorname, Nachname, Geburtsdatum, Geschlecht, Anschrift
  (Straße, PLZ, Ort, Land), E-Mail, Telefon. Nur der Name ist Pflicht; was eine Rolle zusätzlich braucht (Mitglied:
  Geburtsdatum für Vertretungen, Benutzer: E-Mail), prüft der jeweilige Vorgang.
- **Benutzer 1:1 zur Person.** `accounts.User` (`AUTH_USER_MODEL`) hat ein `OneToOneField` auf die Person. Der Benutzer ist
  der Zugang der Person, kein eigener Mensch. Wird die Person gelöscht, entfällt der Benutzer.
- **Rollen sind feste Typen im Code** (siehe [0001](0001-technische-grundlagen.md)), keine frei definierbaren Daten. Sie liegen nicht alle
  in einer Tabelle, sondern dort, wo sie Daten brauchen:

  | Rolle | Speicherung |
  |---|---|
  | Benutzer | `accounts.User` |
  | Vereinsmitglied | `ClubMembership`: höchstens eine Zeile je Person (Eintritt, Austritt, Mitgliedsnummer) |
  | Abteilungsmitglied | `DepartmentMembership`: eine Zeile je Abteilung und Zeitraum |
  | Übungsleiter, Abteilungsleiter, Abteilungsadministrator, Vereinsleiter, Vereinsadministrator | `RoleAssignment` mit `kind` und optionaler Abteilung |
  | Vertreter | `Representation`: Verknüpfung vertretende → vertretene Person, m:n |
  | Gast | folgt in Etappe 2 |

- **Bezug der Rollen.** Vereinsleiter und Vereinsadministrator gelten für den Verein (keine Abteilung), Abteilungsleiter
  und Abteilungsadministrator brauchen eine Abteilung; der Übungsleiter gilt für eine Abteilung oder den Verein. Das
  erzwingen Check-Constraints in der Datenbank, dazu eindeutige Paare je Person, Rolle und Bezug.
- **Mitgliedschaften.** Abteilungsmitglied setzt Vereinsmitglied voraus. Die Rollen sind unabhängig voneinander:
  Nicht-Mitglieder dürfen Übungsleiter, Abteilungsleiter oder Abteilungsadministrator sein.
- **Austritt aus dem Verein** beendet am selben Tag alle offenen Abteilungszeiträume und entzieht alle Rollen mit Bezug
  auf eine Abteilung. Die Rollen des Vereins (Vereinsleiter, Vereinsadministrator, Übungsleiter des Vereins) bleiben, bis
  jemand sie entzieht.
- **Wiedereintritt in den Verein** nutzt dieselbe `ClubMembership`-Zeile: Eintritt und Austritt werden überschrieben, eine
  Historie der Vereinszeiträume gibt es nicht (nur für Abteilungen, siehe [0003](0003-abteilungen-zeitraeume-und-felder.md)).
  Ein Eintrittsdatum, das sich mit der bestehenden Mitgliedschaft überschneidet, wird mit einer verständlichen Meldung
  abgelehnt.
- **Vertreter** verknüpft Personen, ein Kind kann mehrere Vertreter haben und ein Vertreter mehrere Kinder. Vertreten
  werden vorerst nur Minderjährige mit Geburtsdatum. Benachrichtigungen gehen an den aktiven Benutzer der Person, sonst
  an die aktiven Benutzer ihrer Vertreter (`people.services.recipients`).
- **Vereinsadministratoren** erhalten Zugang zur technischen Verwaltung (`is_staff`/`is_superuser` am Benutzer), solange
  sie die Rolle haben.
- **Erster Zugang.** Solange es keinen Benutzer gibt, richtet die Einrichtungsseite mit einem Code aus dem Container-Log
  die erste Person als Vereinsadministrator ein (siehe [0007](0007-einrichtung-und-mail-versand-im-portal.md)).
- **Löschen:** `AuditEntry` und andere Bezüge verweisen mit `person_id`/`user_id` als Zahl, nicht per Fremdschlüssel, damit
  das Protokoll nach dem Löschen bestehen bleibt.

## Konsequenzen

- ➕ Eine Person, ein Datensatz: kein Abgleich zwischen Mitglied, Benutzer und Gast, keine doppelte Erfassung beim
  Wechsel von Gast zu Mitglied (Etappe 2).
- ➕ Fachbereiche hängen nur an `Person`; sie müssen nicht wissen, ob jemand sich anmeldet.
- ➕ Ein Benutzer kann nicht ohne Person existieren; Benachrichtigungen und Rechte haben immer eine Person als Bezug.
- ➖ Ohne Zeilenhistorie im Verein lässt sich nur der letzte Vereinszeitraum nachvollziehen (die Änderungen stehen im
  Protokoll). Eine Tabelle für Vereinszeiträume lässt sich später ergänzen.
- ➖ Rollen in zwei Arten von Tabellen (Mitgliedschaften und `RoleAssignment`): Rolleninhaber der Abteilung ergeben sich
  aus beiden; Abfragen laufen deshalb über `rights.py` und `people/services.py`.
- ➖ Eine neue Rolle braucht Code und ein Release.

## Verworfene Alternativen

- **Getrennte Modelle Benutzer, Mitglied, Gast:** zwingen zu Abgleich und Doppelerfassung, sobald dieselbe
  Person mehrere Funktionen hat.
- **Eine Rollentabelle für alles, auch Mitgliedschaften:** Zeiträume und Mitgliedsnummer passen nicht in dieselbe Zeile
  wie „Übungsleiter in Abteilung X“; Constraints würden unlesbar.
- **Frei definierbare Rollen als Daten:** Die Rechte hängen im Code an den Rollen. Datenbankgesteuerte Rollen würden
  getestete Rechte durch Konfiguration ersetzen.
- **Django-`User` als Person:** Dann wäre jede Person ein Benutzer, auch Kinder ohne Zugang und externe Übungsleiter.
