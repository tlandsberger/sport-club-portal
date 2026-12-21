# Etappe 2 – Veranstaltungen und Termine

- Datum: 2026-12-21
- Grundlage: [Vereinsportal-Entwurf](2026-12-20-vereinsportal-design.md), Abschnitte 5.5, 6, 8 und 11
- Status: Entwurf, Freigabe durch den Maintainer ausstehend

## 1. Absicht

Mitglieder sollen im Portal sehen, welche Termine für sie anstehen, und sich an- und abmelden. Übungsleiter sollen
ihre Termine besetzen, vertreten und ihre Stunden bestätigen, Leitung und Administration ihre Veranstaltungen
pflegen. Das ist der Kern, für den Vereinsmitglieder das Portal täglich öffnen, und die Grundlage der
Übungsleiterabrechnung (Etappe 3).

Fachlich bleibt alles so, wie es sich bewährt hat (Zeitpläne, Rhythmus, Zielgruppen, Teilnahme mit Funktionen,
Warteliste, Vertretungen, Ferien, Gäste, Schnellzugang, Kalender-Abo, Anhänge, Export). Neu ist der Bezug auf das
Fundament: Teilnehmer sind **Personen**, jede Veranstaltung hat einen **Veranstalter** (Abteilung oder Verein), und
Rechte und Sichtbarkeit laufen über `portal/people/rights.py`.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**

- Alle Funktionen aus Abschnitt 8 des Vereinsportal-Entwurfs, für Ein- und Mehrspartenvereine.
- Mitglieder sehen nur, was sie betrifft (Abschnitt 5); in einem Verein mit vielen Abteilungen bleibt „Termine“
  übersichtlich.
- Die Bedienung folgt dem Fundament (Seitenkopf, eine Hauptaktion, „Weitere Aktionen“, Hilfe je Bereich).

**Nicht-Ziele**

- Übungsleiterabrechnung (Etappe 3). Etappe 2 liefert die bestätigten Stunden und eine Schnittstelle zum Sperren
  von Terminen, mehr nicht.
- Anwesenheitserfassung.
- Eine vereinsweite Liste „Alle Veranstaltungen“ für Mitglieder (bewusst zurückgestellt, Abschnitt 5).
- Zusammenführen doppelter Gast-Personen.
- Mitgelieferte sportartspezifische Arten, Funktionen oder Zielgruppen.

**Anti-Ziele** (wäre ein Fehlschlag, auch wenn es technisch läuft)

- Ein Mitglied sieht Termine oder Teilnehmer fremder Abteilungen oder nimmt an ihnen teil.
- Übungsleiter kommen über Teilnehmerlisten an eine Personenliste heran.
- Eine Abteilung ändert über Veranstaltungen Rumpfdaten von Personen, die nicht ihre Gäste sind.
- Vereinsname, Sportart oder feste Funktionsnamen im Code.

## 3. Rahmenbedingungen

- Alles aus `CLAUDE.md` (Rechte nur über `rights.py`, Audit, `notify`/`notify_person`, CSP, DaisyUI-Themes, Hilfe,
  axe, Vereinsneutralität, keine Abwärtskompatibilität zu Vorversionen nötig).
- Eine neue App `portal.events`. `portal.people` kennt `portal.events` nicht; wo Personen-Logik Veranstaltungen
  braucht (Personen der Abteilung inklusive Gäste), dockt `events` über eine Registrierung oder ein Signal an.
- SQLite: Termine werden im Voraus erzeugt (höchstens 12 Monate), Zielgruppen bei jedem Aufruf berechnet. Abfragen
  müssen für einige tausend Personen und Termine ohne N+1 auskommen.
- Neue Abhängigkeiten nur, wo nötig: `icalendar` (Ferien-Import, Kalender), `openpyxl` (Export), `segno` (QR-Code).

## 4. Gewählter Weg

| Weg | Bewertung |
|---|---|
| **Bestehende Veranstaltungslogik als neue App portieren und an das Fundament anpassen** | **Gewählt.** Übernimmt die erprobten Regeln, ändert Datenmodell, Rechte und Zielgruppen dort, wo das Fundament es verlangt. Entspricht dem Grundsatz „neues Fundament, Fachbereiche in Etappen portieren“. |
| Von Grund auf neu entwerfen | Verworfen: erfindet Rhythmus, Vertretungen, Warteliste, Ferien und Benachrichtigungen neu, ohne fachlichen Gewinn, mit mehr Fehlerrisiko. |
| 1:1 kopieren und umbenennen | Geht nicht: Das alte Modell trennt Mitglieder und Gäste und kennt nur eine Abteilung. |

**Zwei PRs** (Festlegung des Builders, vom Maintainer bestätigt):

- **2a – Kern:** Veranstaltungen, Arten, Funktionen, Zielgruppen und Vorlagen, Zeitpläne und Termine mit
  Rhythmus, Teilnahme mit Warteliste, Vertretungen und Stunden bestätigen, Ferien und Feiertage, „Termine“ und
  Favoriten, Benachrichtigungen mit Branding des Veranstalters.
- **2b – Zugänge von außen und Extras:** Gäste mit öffentlichem Anmeldelink und Gast-Seite, Schnellzugang per Code
  und QR-Code, Kalender-Abo, Anhänge, Excel-Export.

Jeder PR hat eigene Tests, E2E, Hilfe, ADRs und Doku. 2a ist allein nutzbar.

**Vorab, eigener kleiner PR – Einrichtung und Mail-Versand in der Oberfläche** (vom Maintainer gewünscht):

- **Einrichtung beim ersten Start:** Solange es keinen Benutzer gibt, erzeugt das Portal beim Start einen einmaligen
  **Einrichtungscode** und schreibt ihn ins Container-Log (z. B. `docker logs`). Alle Seiten führen dann zu
  „Portal einrichten“; die Seite fragt den Code ab (Fehlversuche begrenzt) und richtet in einem Ablauf ein:
  Verein (Name, Kurzname), die eigene Person (Vorname, Nachname, E-Mail) mit Benutzer und Rolle
  Vereinsadministrator, Anmeldung per Passwort oder Passkey, danach den Mail-Versand mit Testmail (überspringbar).
  Sobald es einen Benutzer gibt, verschwindet die Seite (404) und der Code ist ungültig. Protokolliert.
  *(Code-Länge, Speicherung als Hash und Begrenzung der Fehlversuche: Festlegung des Builders.)*
- **Mail-Versand:** Seite „E-Mail-Versand“ unter „Verein“, nur für Vereinsadministratoren: Server, Port,
  Verschlüsselung (STARTTLS, SSL/TLS, keine), Benutzername, Passwort, Absenderadresse (Absendername gibt es am Verein
  schon). „Testmail senden“ an die eigene Adresse, mit der Fehlermeldung des Servers bei einem Fehler. Passwort
  verschlüsselt gespeichert (Schlüssel abgeleitet aus `PORTAL_SECRET_KEY`), nie angezeigt; leer lassen behält das
  bisherige. Änderungen im Protokoll, das Passwort nur als „geändert“. Ohne Einrichtung gehen Mails nicht raus, die
  Oberfläche weist Vereinsadministratoren darauf hin.
- **Entfällt:** `PORTAL_INITIAL_ADMIN_EMAIL` und alle `PORTAL_EMAIL_*`-Variablen (keine Abwärtskompatibilität nötig).
  Für Entwicklung und Tests bleibt ein Mail-Backend über die Settings (Konsole bzw. Datei), nicht über den Verein.
  *(Festlegung des Builders.)*
- CLAUDE.md, `docs/betrieb.md`, Hilfe und E2E-Umgebung werden angepasst: Einrichtung und Mail-Versand sind
  Vereinseinstellungen.

## 5. Sichtbarkeit (vom Maintainer entschieden)

Ein Benutzer sieht einen **Termin**, wenn eine der folgenden Bedingungen für ihn selbst oder eine von ihm vertretene
Person gilt:

1. Die Person ist am Tag des Termins **aktives Mitglied der veranstaltenden Abteilung**.
2. Bei einer **Vereinsveranstaltung**: Die Person ist am Tag des Termins aktives Vereinsmitglied.
3. Die Person hat eine Teilnahme am Termin (jeder Status, auch Warteliste und Übungsleiter-Funktion).
4. Die Person ist **Übungsleiter des Veranstalters** (Abschnitt 6.3): Sie sieht alle Termine des Veranstalters, um
   Funktionen zu übernehmen und zu vertreten.

Dazu sehen **Leiter und Administratoren** alle Veranstaltungen ihrer Abteilungen, **Vereinsleiter und
Vereinsadministratoren** alle.

- Eine **Veranstaltung** gilt als sichtbar, wenn mindestens ein kommender oder vergangener Termin sichtbar ist; die
  Verwaltungsseite der Veranstaltung sehen nur, die sie verwalten (6.2).
- Außerhalb der Sicht: 404. Sichtbar ohne Recht zur Aktion: 403. Templates spiegeln das.
- **Keine Teilnahme an fremden Abteilungen** (vom Maintainer entschieden): Mitglieder nehmen nur an Veranstaltungen
  ihrer eigenen Abteilungen und des Vereins teil. Zielgruppen können keine anderen Abteilungen einschließen.
- Es gibt **keine** Liste „Alle Veranstaltungen“ des Vereins für Mitglieder.
- Umsetzung als zentrale Abfrage in `events/services.py` (`visible_occurrences(user)`), die `rights.py` nutzt.
  Diese Funktion ist der einzige Weg zu Terminlisten, Kalender-Abo, Favoriten und Schnellzugang.

## 6. Datenmodell und Fachregeln

### 6.1 Veranstalter

- `Event.department`: Abteilung, oder leer für den **Verein**.
- Arten, Funktionen, Zielgruppen-Vorlagen und Ferien gehören je einem Veranstalter (Abteilung oder Verein,
  gleiches Feld `department`, leer = Verein).
- **Einspartenverein** (genau eine Abteilung): Wer nur Rechte in der Abteilung hat, sieht keine Auswahl; neue
  Veranstaltungen gehören der Abteilung. Vereinsleiter und Vereinsadministratoren wählen zwischen „Verein“ und der
  Abteilung. Spalten und Filter nach Abteilung erscheinen erst ab zwei Abteilungen. *(Festlegung des Builders.)*
- **Keine Startwerte** (vom Maintainer entschieden): Das Portal legt weder Arten noch Funktionen an. Die Art einer
  Veranstaltung ist optional; ohne Arten des Veranstalters entfällt das Feld. Solange ein Veranstalter keine Funktion
  hat, lassen sich keine Übungsleiter einteilen; Leitung und Administration sehen dann einen Hinweis mit Link zu
  „Funktionen“ (für Administratoren) bzw. „Wende dich an die Administration“. *(Festlegung des Builders.)*
- **Abteilung deaktivieren** geht nur, wenn sie keine kommenden, nicht abgesagten Termine hat; das Portal nennt sie.
  Vergangene Termine und Stunden bleiben für Vereinsleiter und Vereinsadministratoren sichtbar (Abrechnung).
  *(Festlegung des Builders.)*

### 6.2 Wer was darf

| Wer | Darf |
|---|---|
| Abteilungsleiter, Abteilungsadministrator (eigene Abteilung); Vereinsleiter, Vereinsadministrator (alle und Verein) | Veranstaltungen, Zeitpläne, Termine, Zielgruppen, Termin-Zielgruppen pflegen; alle Teilnehmerlisten; Ausnahmen eintragen; Ferien und Feiertage pflegen und importieren; Übungsleiter einteilen |
| Abteilungsadministrator, Vereinsadministrator | zusätzlich Arten, Funktionen und Zielgruppen-Vorlagen (Rechtetabelle 6.2 des Vereinsportal-Entwurfs) |
| Übungsleiter mit Funktion am Termin | Termin leiten: ändern, absagen, Hinweis, Teilnehmerliste, Ausnahmen, eingeteilte Übungsleiter des Termins ändern, übertragen |
| Übungsleiter des Veranstalters, fest eingeteilt in einem laufenden Zeitplan | zusätzlich einzelne Termine der Veranstaltung anlegen |
| Mitglied, Vertreter | sichtbare Termine sehen, sich und vertretene Personen an- und abmelden, Favoriten setzen |

- Neue Rechtefunktionen in `rights.py`, jeweils mit Bezug auf den Veranstalter: `can_manage_events(user, department)`,
  `can_configure_events(user, department)` (Arten, Funktionen, Vorlagen). Termin-bezogene Prüfungen (`can_lead`,
  `can_see_participants`, `can_take_role`, `can_add_occurrence`) in `events/services.py`, aufbauend auf `rights.py`.
- Niemand bekommt über eine Funktion Rechte an Personen außerhalb der Teilnehmerliste.
- Freigaben gibt es in Etappe 2 keine; Stunden bestätigt die Person selbst (6.6).

### 6.3 Übungsleiter des Veranstalters

- **Abteilungsveranstaltung:** Personen mit Rolle Übungsleiter dieser Abteilung.
- **Vereinsveranstaltung:** Personen mit Rolle Übungsleiter des Vereins (ohne Abteilung) **und** Übungsleiter jeder
  Abteilung. *(Festlegung des Builders: Vereinsveranstaltungen wie ein Ferienlager werden oft von
  Abteilungs-Übungsleitern betreut.)*

### 6.4 Veranstaltung, Zeitplan, Termin

Übernommen wie bisher, angepasst an Personen:

- `Event`: Veranstalter, Art (optional), Name, Ort, Beschreibung, Zielgruppenmodus (Vorgabe/Empfehlung), Höchstzahl,
  „Übungsleiter zählen zur Höchstzahl“, „Gäste willkommen“ (Wirkung erst in 2b), abgefragte Abteilungsfelder (6.5).
- `Schedule`: Wochentag, Uhrzeit von–bis, gültig von–bis, Rhythmus (alle x Wochen ab „Gültig ab“ oder n-ter bzw.
  letzter Wochentag im Monat), Regel für den Anmeldezeitraum (öffnet X Stunden vorher, schließt Y Stunden vorher),
  „Fällt aus in“ (Ferien und Feiertage, 6.8), fest eingeteilte Übungsleiter (`ScheduleTrainer`: Person, Funktion).
- `Occurrence`: Datum, Zeit, Ort, Hinweis, abgesagt (mit Grund und optional Ferien-Zeitraum), „findet doch statt“,
  Anmeldezeitraum, eigene Zielgruppen, `is_modified`, `trainer_missing_since`.
- Termine aus Zeitplänen werden höchstens 12 Monate im Voraus erzeugt, der Horizont rollt beim Aufruf nach
  (`ensure_generated`). Änderungen an Zeitplänen erzeugen nur zukünftige, unberührte Termine neu; die übrigen werden
  der Leitung genannt.
- „Veranstaltung anlegen“ fragt nach den Terminen: einmalig, wiederkehrend (Wochentage, je Wochentag ein Zeitplan)
  oder später; optional fest eingeteilte Übungsleiter. `services.create_event` legt alles atomar an.
- Absagen einzeln oder für einen Zeitraum; „Hat nicht stattgefunden“ nach Beginn.

### 6.5 Zielgruppen

- Eine Zielgruppe gehört zur Veranstaltung, Bezeichnung optional, alle Kriterien optional. Innerhalb einer
  Zielgruppe UND, zwischen Zielgruppen ODER; ohne Zielgruppe passt jeder aus dem **Grundkreis**.
- **Grundkreis** (welche Personen überhaupt in Frage kommen):
  - Abteilungsveranstaltung: aktive Mitglieder der Abteilung am Tag des Termins. Andere Abteilungen lassen sich nicht
    einschließen (vom Maintainer entschieden).
  - Vereinsveranstaltung: alle aktiven Vereinsmitglieder am Tag des Termins; eine Zielgruppe kann zusätzlich auf
    Mitglieder ausgewählter Abteilungen einschränken. *(Festlegung des Builders.)*
- **Kriterien:** Alter von–bis nach Jahrgang (Jahr des Termins minus Geburtsjahr), Geschlecht, und Werte von
  **Abteilungsfeldern**:
  - Zahl: von–bis
  - Auswahl und Mehrfachauswahl: mindestens einer der gewählten Werte
  - Ja/Nein: ja oder nein
  - Text- und Datumsfelder sind keine Kriterien. *(Festlegung des Builders.)*
  - Nutzbar sind nur die aktiven Felder der veranstaltenden Abteilung; sie prüfen das Abteilungsprofil der Person
    in dieser Abteilung. Der Verein hat keine eigenen Felder, Vereinsveranstaltungen kennen deshalb nur Alter,
    Geschlecht und Abteilung.
- **Fehlender Wert** bei einem Feldkriterium: „vielleicht passend“. Die Person darf sich anmelden, die Oberfläche bittet
  um den Wert (wo sie ihn selbst pflegen darf). Fehlendes Geburtsdatum bei Alterskriterium: ebenso.
- **Vorgabe/Empfehlung** je Veranstaltung wie bisher (bei Empfehlung `off_target` an der Teilnahme, Hinweis an die
  Übungsleiter des Termins, ohne Übungsleiter an die Leitung).
- **Zielgruppen je Termin:** Kopie der Zielgruppen der Veranstaltung, die nur Leitung und Administration anpassen;
  „Wieder wie die Veranstaltung“ löscht die Kopie.
- **Vorlagen** je Veranstalter: „Als Vorlage speichern“ und „Aus Vorlage übernehmen“ **kopieren** die Kriterien.
- **Angaben bei der Anmeldung** (vom Maintainer entschieden): Jede Veranstaltung legt selbst fest, was sie bei der
  Anmeldung erhebt; voreingestellt ist nichts. Zwei Arten, beliebig kombinierbar:
  - **Abteilungsfelder** der veranstaltenden Abteilung (ersetzt die bisherige Gewichtsabfrage): vorbelegt aus dem
    Abteilungsprofil, gespeichert an der Teilnahme und ins Profil übernommen, wenn das Feld selbst änderbar ist.
  - **Eigene Fragen** der Veranstaltung (`EventQuestion`: Text, Art wie bei Abteilungsfeldern – Text, Zahl, Auswahl,
    Mehrfachauswahl, Ja/Nein –, Pflicht, Reihenfolge), z. B. T-Shirt-Größe oder Übernachtung. Die Antwort steht nur an
    der Teilnahme, nicht im Profil, erscheint in Teilnehmerliste und Export und geht mit der Teilnahme. Auch
    Vereinsveranstaltungen können so Angaben erheben.
  - Pflichtangaben müssen bei der Anmeldung ausgefüllt sein; wer eine Person als Ausnahme einträgt, darf sie leer
    lassen. Änderungen an Fragen nach ersten Anmeldungen gelten nur für neue Antworten. *(Festlegung des Builders.)*
- Das Ergebnis wird bei jedem Aufruf berechnet. Für Listen gibt es eine gebündelte Berechnung über viele Personen und
  Termine (Profile, Mitgliedschaften und Geburtsdaten vorab laden), keine Abfrage je Person.

### 6.6 Teilnahme mit Funktionen

- **Begriff „Funktion“** (vom Maintainer gewünscht): Was bisher „Rolle am Termin“ hieß (Trainer, Co-Trainer,
  Betreuer …), heißt **Funktion**. Funktionen gehören zu den Übungsleitern und bestimmen in Etappe 3 die
  Abrechnungssätze; „Rolle“ bleibt den Rollen einer Person vorbehalten (Mitglied, Übungsleiter, Leiter …).
  Teilnehmer haben **keine** Funktion. *(Festlegung des Builders: Damit entfallen die Schalter „Team“, „nur
  Übungsleiter“ und „Rolle bei Anmeldung“ des bisherigen Modells – jede Funktion ist eine Übungsleiter-Funktion.)*
- `Participation`: Termin, **Person**, Funktion (leer = Teilnehmer), Status (angemeldet, Warteliste, abgemeldet),
  `off_target`, abgefragte Werte, Hinweis, bestätigte Minuten, bestätigt am/von. Eindeutig je Person und Termin.
- `EventFunction` je Veranstalter: Name, Reihenfolge, aktiv, Veranstaltungsarten (leer = alle), abrechnungsrelevant.
- **Anmelden** dürfen sich Personen aus der Zielgruppe (bei Empfehlung alle, die den Termin sehen), innerhalb des
  Anmeldezeitraums; mit Höchstzahl Warteliste, Nachrücken mit Benachrichtigung. Abmelden bis zum Anmeldeschluss.
  Ausnahmen (außerhalb der Zielgruppe, nach Schluss, über die Höchstzahl) tragen Leitung und Übungsleiter des
  Termins ein, und zwar **nur aktive Mitglieder der veranstaltenden Abteilung oder Gäste** (vom Maintainer
  entschieden; bei Vereinsveranstaltungen aktive Vereinsmitglieder). Die Suche zeigt nur Name und Jahrgang, braucht
  mindestens drei Zeichen und liefert höchstens zehn Treffer. *(Festlegung des Builders.)*
- **Funktionen übernehmen** darf nur, wer Übungsleiter des Veranstalters ist (6.3) **und einen eingerichteten,
  aktiven Benutzer hat** (vom Maintainer entschieden, kann später gelockert werden). Das gilt beim Selbsteintragen,
  Einteilen, Übertragen, Vertreten und für fest eingeteilte Übungsleiter eines Zeitplans. Ein Kind als Co-Trainer
  braucht also einen eigenen Zugang und die Rolle Übungsleiter in der Abteilung. Die Seite „Funktionen“ nennt
  Übungsleiter ohne Benutzer. Wird ein Benutzer deaktiviert, bleiben bestehende Einteilungen stehen; die Leitung
  sieht sie am Termin markiert. *(Letzteres Festlegung des Builders.)*
- **Teilnehmerliste** sehen Leitung und Administration sowie Übungsleiter des Termins ab Einteilung bis 14 Tage nach dem
  Termin: Name, Jahrgang, abgefragte Felder und Antworten auf eigene Fragen, Kriterien-Felder des Veranstalters, Hinweis, Notfallkontakt (Telefon
  der Person, Name und Telefon bzw. E-Mail ihrer Vertreter).
- **Stunden bestätigen:** nach dem Termin für abrechnungsrelevante Funktionen; bestätigen die Person selbst oder ihre
  Vertreter (wie das Einreichen in Etappe 3). Zurücknehmen, solange nicht gesperrt. „Meine Stunden“ listet sie.
- **Sperre:** `events.services.register_lock(callback)` – Etappe 3 meldet darüber gesperrte Termine; gesperrte
  Termine lassen keine Änderung an Übungsleitern, Zeit oder bestätigten Stunden zu. In 2a ohne Nutzer, aber getestet.

### 6.7 Vertretungen

Wie bisher: am Termin je Zeile „Übertragen“ (eigene Zeile oder Leitung), „Vertreten“ (fremde Zeile, wenn man die
Funktion übernehmen darf), „Austragen“ (eigene Zeile oder Leitung), „Mich als … eintragen“. Sofort gültig, protokolliert,
Benachrichtigung an Betroffene. Wird vor dem Termin der letzte abrechnungsrelevante Übungsleiter ausgetragen:
Rückfrage, sofortige Nachricht an die Leitung des Veranstalters, `trainer_missing_since`, Erinnerung zwei Tage vorher.

### 6.8 Ferien und Feiertage

- `Closure` (benannte Gruppe, z. B. „Herbstferien“) mit `ClosurePeriod` (von–bis), **je Veranstalter**: Verein oder
  Abteilung. Ein Zeitplan wählt beliebig aus den Einträgen des Vereins und seiner Abteilung.
- Pflege und iCal-Import (Vorschau: neu, geändert, vorhanden; Doppeltes an UID, sonst am Zeitraum) durch
  Leitung und Administration des Veranstalters, für den Verein durch Vereinsleiter und -administratoren.
- Abgleich wie bisher: kommende Termine in einem Zeitraum werden abgesagt und merken sich den Zeitraum; fällt der
  Zeitraum weg, finden sie wieder statt; „Findet doch statt“ nimmt einen Termin aus. Nachrichten gebündelt je
  Empfänger und Eintrag.
- Der Import erkennt Ferien am Wort „ferien“ im Namen; alles andere landet in „Feiertage“. Das ist an deutsche
  Ferienkalender gebunden, aber nicht an einen Verein oder eine Sportart. *(Festlegung des Builders.)*

### 6.9 „Termine“ und Favoriten

- Seite **„Termine“** (Startseite zeigt die nächsten): jeder Termin einmal, darunter die eigenen Personen (selbst und
  vertretene), für die er passt oder die eingetragen sind, mit Status und eigenem Knopf. Mit nur einer eigenen Person
  stehen Status und Knopf in der Zeile.
- Filter: „Meine Termine“ (passend, eingetragen, mit Funktion, Favoriten; Standard), „Favoriten“, Abteilung (ab zwei
  sichtbaren Veranstaltern), Veranstaltung. Sichtbare, aber nicht passende Termine stehen zugeklappt unter „Weitere
  Termine“.
- **Favoriten** (statt „Folgen“, Code `EventFavorite`, eindeutig je Person und Veranstaltung): Stern je eigener
  Person auf Termin-Zeile und Termin-Seite. Wirkung: Termine erscheinen unter „Meine Termine“ auch ohne passende
  Zielgruppe; „Anmeldung offen“ und die Erinnerung vor dem Anmeldeschluss kommen, wenn die Person sich selbst anmelden
  darf; im Kalender-Abo (2b) als „unter Vorbehalt“. Nur sichtbare Veranstaltungen lassen sich favorisieren; wird eine
  Veranstaltung unsichtbar, bleibt der Favorit wirkungslos. Kein Protokolleintrag (Vorliebe, keine Vereinsdaten).
- „Meine Stunden“ für Übungsleiter.

### 6.10 Benachrichtigungen

Über `notify_person` (Empfänger über `recipients`), Schlüssel je Anlass und Termin gegen Doppeltes:
Anmeldung offen, Erinnerung Anmeldeschluss (nur Einzeltermine), Absage, Änderung, Nachrücken, Übergabe/Vertretung,
außerhalb der Zielgruppe, Übungsleiter fehlt, Stunden bestätigen, Ferien (gebündelt).

- **Branding des Veranstalters:** Mail-Kopf mit Logo und Name der Abteilung, wenn sie ein eigenes Branding hat und
  der Verein es erlaubt, sonst des Vereins. Absendername bleibt der des Vereins. *(Festlegung des Builders.)*
- Wiederkehrende Jobs über `register_periodic`/`register_daily`.

### 6.11 Gäste (2b)

- Ein Gast ist eine **Person mit der Rolle Gast**, bezogen auf den Veranstalter (`RoleKind.GUEST`, Abteilung oder
  leer). Kein Benutzer; persönliche Gast-Seite über einen Schlüssel.
- **Gastdaten** (`GuestProfile` 1:1 zur Person): Heimatverein, Notfallkontakt, bei Minderjährigen
  Erziehungsberechtigte (Freitext), Zeitpunkt der Zustimmung zum Datenschutzhinweis. Rumpfdaten an der Person;
  abgefragte Abteilungsfelder im Abteilungsprofil des Veranstalters.
- **Nur bei „Gäste willkommen“.** Zielgruppen gelten nach Alter, Geschlecht und den abgefragten Feldern; der
  Grundkreis (Mitgliedschaft) gilt für Gäste nicht. Gäste zählen zur Höchstzahl.
- **Wege:** (1) Übungsleiter des Termins oder Leitung tragen ein, sofort gültig, auch als Ausnahme, und dürfen dabei die Daten des Gastes
  erfassen und ändern (Ausnahme zu „Abteilungen ändern keine Rumpfdaten“, 6.2 des Vereinsportal-Entwurfs).
  (2) Öffentlicher Anmeldelink je Veranstaltung, neu erzeugbar: Terminauswahl, Daten, Datenschutzhinweis, Double-Opt-in
  (Bestätigung per Knopf, unbestätigt nach 24 Stunden gelöscht), Honeypot und höchstens 10 Anmeldungen je IP-Adresse
  und Stunde. Jede Link-Anmeldung legt eine **neue** Person an.
- **Gast-Seite:** Termine mit Status, bestätigen, absagen bis Anmeldeschluss, weitere offene Termine, eigene Daten
  ändern, freigegebene Anhänge. Alles an Gäste per Mail, mit Kalenderdatei (UID je Termin und Person).
- **Datenschutzhinweis für Gäste** als neuer Text am Verein (`Club.guest_privacy_text`), gepflegt unter „Verein“.
- **Personen der Abteilung** umfassen Gäste ihrer Veranstaltungen (`rights.department_persons`).
- **Löschen:** Die Rolle Gast endet 90 Tage nach dem letzten Termin der Person; ist sie die letzte tragende Rolle,
  wird die Person gelöscht (nächtlicher Job). *(Festlegung des Builders: zieht diesen Teil aus Etappe 5 vor, weil er
  nur Gäste betrifft und ohne ihn Gastdaten unbegrenzt liegen blieben.)*

### 6.12 Schnellzugang, Kalender-Abo, Anhänge, Export (2b)

- **Schnellzugang:** `QuickLink` mit 6-stelligem Code (ohne verwechselbare Zeichen) für Termin oder Veranstaltung,
  `/q/<code>/` mit Login-Pflicht, Eingabefeld auf „Termine“, QR-Code mit `segno` als SVG/PNG über eigene Views.
  Ein Code führt nur weiter, wenn das Ziel für den Benutzer sichtbar ist (5), sonst „Code nicht gefunden.“ Anzeigen
  dürfen Leitung (Veranstaltung) und wer den Termin leitet.
- **Kalender-Abo:** je Benutzer und eigener Person (selbst, vertretene), eigener Schlüssel, Prüfung bei jedem Abruf
  (aktiver Benutzer, Person noch eigene/vertretene), Inhalt: Teilnahmen der letzten 180 Tage und kommende, abgesagte
  als „Abgesagt: …“, Favoriten ohne Teilnahme als „unter Vorbehalt“. Keine Daten anderer Personen.
- **Anhänge** an der Veranstaltung: PDF, JPG, PNG, DOCX, XLSX, ODT bis 10 MB, ausgeliefert nur über Views mit
  Rechteprüfung, Schalter „Für Gäste sichtbar“. Pflege durch Leitung und Administration des Veranstalters,
  protokolliert.
- **Excel-Export:** Termin (wer die Teilnehmerliste sieht) und Veranstaltung mit Zeitraum (Leitung und
  Administration: Blätter „Teilnahmen“ und „Anwesenheit“). Spalten aus den Feldern des Veranstalters. Im Speicher
  erzeugt, protokolliert.

## 7. Datenschutz und Protokoll

- Protokolliert werden: Anlegen, Ändern und Löschen von Veranstaltungen, Zeitplänen und Terminen; jede Änderung an
  Teilnahmen durch Dritte (Ausnahmen, Übungsleiter einteilen, Übertragen, Vertreten), Stunden bestätigen und zurücknehmen; Ferien
  (Import, Abgleich); Gäste (Anlegen, Daten, Löschen); Exporte; neue Kalender-Links. Bezug über `person_id`.
- Favoriten und Abrufe des Kalender-Abos werden nicht protokolliert.
- Die Auskunft (Etappe 5) bekommt Teilnahmen, Favoriten, Kalender-Abos (ohne Schlüssel) und Gastdaten; die
  Export-Funktionen dafür entstehen jeweils mit dem Modell in `events/services.py`.

## 8. Hilfe und Doku

- **2a:** Kapitel „Termine“ (Mitglieder, Vertreter), „Übungsleiter“ (Funktionen, Vertretungen, Stunden),
  „Veranstaltungen verwalten“ (Leitung, Administration, Ferien und Feiertage, Arten, Funktionen, Vorlagen).
- **2b:** „Gäste“, „Kalender abonnieren“, Schnellzugang, Anhänge und Export in den bestehenden Kapiteln.
- ADRs für die Entscheidungen dieser Etappe (Sichtbarkeit, Veranstalter und Grundkreis, Funktionen, Felder als Kriterien,
  Gäste als Personen, Favoriten), Architektur und Betrieb nachziehen; Demodaten (`seed_demo`) um Veranstaltungen
  beider Abteilungen und des Vereins erweitern.

## 9. Was der Builder entscheidet

- Modell- und Feldnamen im Detail, Aufteilung in Module (`services.py`, `targeting.py`, `closures.py` …).
- Wie die Zielgruppen-Berechnung gebündelt wird (Vorladen, Ergebnis je Anfrage zwischenspeichern).
- Wie `people` von Gästen erfährt (Registrierung einer Abfrage, ohne Import von `events`).
- Reihenfolge und Zuschnitt der Aufgaben im Plan, solange 2a und 2b je ein PR sind.
- Die mit *(Festlegung des Builders)* markierten Punkte oben.
