# Etappe 5 – Datenschutz vollständig

- Stand: 2026-12-23
- Bezug: Gesamtentwurf `2026-12-20-vereinsportal-design.md` (5.2 Rollen, 5.4 Vertretung, 5.5 Gast, 5.6 Lebenszyklus
  und Löschen, 11 Datenschutz, 12 Etappen), Etappe 2 (Gäste, Auskunftsteile), Etappe 3 (Abrechnungen, `PROTECT`),
  Etappe 4 (eigene Aufbewahrung von Erklärungen, Nachweisen, Einwilligungen)

## 1. Zweck

Das Portal soll nach dieser Etappe produktiv laufen können. Dafür fehlt der Datenschutz im engeren Sinn: Personen
bekommen Auskunft über ihre Daten, und das Portal löscht Personen und Benutzer, sobald nichts sie mehr trägt, nach
festen Fristen. Vertretungen enden mit der Volljährigkeit. Dazu der Abschluss der Hilfe und der Betriebsdoku.

**Erfolg:**
- Eine Person (bzw. ihr Vertreter) lädt unter „Meine Daten“ die vollständige Auskunft als Seite, PDF und JSON.
- Wer aus dem Verein austritt und keine andere tragende Rolle hat, ist 3 Monate später samt allem gelöscht, ohne dass
  jemand daran denken muss; vorher weiß die Person (bzw. ihr Vertreter) Bescheid.
- Am 18. Geburtstag endet die Vertretung von selbst; die Vertreter wurden einen Monat vorher informiert.
- Der Verein kann eine Person auf Wunsch sofort löschen und sieht vorher, was verschwindet.

**Nicht-Ziele:** Buchhaltung oder steuerliche Aufbewahrung im Portal (die Kasse bewahrt PDF und CSV der Abrechnungen
selbst auf), Pseudonymisieren für Statistik, Vertretung Volljähriger (Betreuung), Zusammenführen von Dubletten,
Löschen aus Backups (sie laufen nach ihrer eigenen Aufbewahrung ab).

**Anti-Ziele:**
- Nie automatisch eine Person löschen, die noch eine tragende Rolle hat; nie (auch nicht auf Wunsch) eine Person,
  deren Abrechnung noch auf Freigabe oder Export wartet (Löschsperre, 5.3).
- Nie ohne vorherige Nachricht automatisch löschen, wenn es jemanden gibt, der sie bekommen kann.
- Keine Geheimnisse in der Auskunft (Passwort-Hash, Passkey-Schlüssel, Tokens, Schlüssel von Gast-Seite,
  Schnellzugang und Kalender-Abo).
- Keine Daten aus fremden Abteilungen in einer Auskunft, die eine Abteilung herunterlädt.

## 2. Festlegungen des Maintainers (23.12.2026)

- Umfang wie Gesamtentwurf Etappe 5 (Auskunft, Löschjobs, Volljährigkeit, Gäste nach 90 Tagen, Abschluss von Hilfe
  und Betriebsdoku).
- **Abrechnungen werden mit der Person gelöscht** (Ansatz A unten). Die Kasse bewahrt PDF und CSV selbst auf. Damit
  keine Auszahlung verloren geht, wartet die Löschung, solange eine Abrechnung eingereicht und noch nicht freigegeben
  ist.
- Vorschlag vom 23.12.2026 angenommen: Auskunft als Seite, PDF und JSON unter „Meine Daten“; Löschen 3 Monate nach
  Austritt mit Mail am Austrittstag und Anzeige in der Personenliste; „Person löschen“ mit Bestätigungsseite;
  Vorankündigung einen Monat vor dem 18. Geburtstag; im Protokoll bleibt nur „Person gelöscht (Grund)“ ohne Namen.
- Nachgefragt und bestätigt (23.12.2026): **„Person löschen“ auf Wunsch geht auch bei aktiven Personen** (Mitglied,
  Übungsleiter, Elternteil), mit deutlicher Warnung auf der Bestätigungsseite. Die **Löschsperre für Abrechnungen**
  gilt, solange eine eingereicht ist, und nach der Freigabe noch bis zum Ende des Folgemonats.

## 3. Ansätze

| Ansatz | Bewertung |
|---|---|
| **A: Abrechnungen und Sätze mit der Person löschen; warten, solange eine Abrechnung eingereicht ist** | **Gewählt.** Das Portal ist keine Buchhaltung; die Kasse hat die Belege. Einfache, einheitliche Löschung. |
| B: Abrechnungen 8–10 Jahre aufbewahren, Person auf Name und Abrechnungsdaten kürzen | Sicher, falls die Kasse nichts aufbewahrt, aber jahrelang Restdaten, eigene Frist und ein zweiter Personenzustand. |
| C: Abrechnungen von der Person lösen (Name als Schnappschuss), Person löschen | Belege bleiben ohne Person; personenbezogen sind sie trotzdem (Name, Beträge) – nur scheinbar gelöscht. |

**Aufbau** *(Festlegung des Builders)*: eine neue App `portal.privacy` für Auskunft, Löschen und Fristen. Sie darf
bestehende Apps importieren; keine bestehende App importiert `privacy`. Andere Apps hängen sich über Registrierungen
an (Teile der Auskunft, Löschsperren, Aufräumen vor dem Löschen), wie in den Etappen 2 bis 4.

## 4. Begriffe

„Auskunft“, „Person löschen“, „Löschung vorgemerkt“ (mit Datum), „tragende Rolle“ nur in Doku und Code, in der
Oberfläche „Grund für die Speicherung“ *(Festlegung des Builders: „tragende Rolle“ versteht niemand)*, „Vertretung
endet“, „Vorankündigung“. Weiter wie bisher: „Benutzer“, „Person“, „Vertreter“, „Gast“.

## 5. Fachliche Regeln

### 5.1 Was eine Person trägt

Eine Person wird gespeichert, solange mindestens eines davon gilt (**tragend**):

- aktive Vereinsmitgliedschaft (kein Austritt oder Austritt heute bzw. in der Zukunft);
- ein aktiver Abteilungszeitraum;
- eine Rolle (Übungsleiter, Abteilungsleiter, Abteilungsadministrator, Vereinsleiter, Vereinsadministrator);
- die Rolle Gast (sie folgt weiter ihrer eigenen 90-Tage-Regel aus Etappe 2);
- sie ist **Vertreter** einer Person, die selbst noch getragen ist (nicht nur noch nicht gelöscht) und noch nicht
  volljährig ist *(Festlegung des Builders)*;
- sie ist in einem laufenden Zeitplan fest eingeteilt *(Festlegung des Builders: sonst verschwänden mit ihr still
  Einträge im Zeitplan)*.

Nicht tragend: ein Benutzer allein, Einwilligungen, Erklärungen, Nachweise, Abrechnungen, Stundensätze, Teilnahmen,
Favoriten, Kalender-Abos.

### 5.2 Löschung vorgemerkt

- Fällt das Letzte weg, was die Person trägt, ist sie **zur Löschung vorgemerkt**: Löschdatum = Tag des Wegfalls
  + 3 Monate (gleicher Kalendertag, sonst Monatsletzter). Beim Vereinsaustritt ist der Tag des Wegfalls das
  Austrittsdatum, sofern danach nichts anderes trägt.
- Ein täglicher Job hält den Wegfall an der Person fest (`unbound_since`), weil sich Rollen und Zeiträume auf vielen
  Wegen ändern (Austritt, Rolle entziehen, Gast-Rolle endet, Vertretung endet). Trägt wieder etwas, wird die
  Vormerkung gelöscht; ändert sich ein eingetragener Austritt, beginnt die Frist neu.
- **Nachricht beim Vormerken** (direkt per Mail wie andere Mitteilungen zum Zugang), mit dem Löschdatum und dem
  Hinweis, dass die Auskunft bis dahin abrufbar ist bzw. beim Verein angefragt werden kann. Empfänger
  *(Festlegung des Builders)*: der Benutzer der Person (auch deaktiviert, an seine Adresse), sonst die Benutzer ihrer
  Vertreter, sonst die E-Mail-Adresse der Person. Ohne Empfänger keine Nachricht; die Löschung geschieht trotzdem.
  Einmal je Vormerkung.
- **Anzeige:** Die Personenliste zeigt bei vorgemerkten Personen „Löschung am TT.MM.JJJJ“ (Badge `badge-ghost`) und
  hat einen Filter „Löschung vorgemerkt“. Die Personenseite zeigt dasselbe mit dem Grund.
- **Gäste:** Die Rolle Gast endet weiter nach 90 Tagen ohne Termin (Etappe 2). War sie das Letzte, wird die Person wie
  bisher sofort gelöscht, ohne 3-Monats-Frist *(bestehende Regel bleibt; der Gast hat die Frist schon hinter sich)*.
  Auch die bisherigen Bindungen des Gast-Löschjobs bleiben (z. B. ehemalige Mitglieder, Abrechnungen): Sie halten
  einen Gast vor dem 90-Tage-Löschen; danach gilt für ihn 5.1/5.2 wie für alle *(Festlegung des Builders)*.
- **Mindestfrist** *(Festlegung des Builders)*: Liegt das errechnete Löschdatum weniger als einen Monat nach der
  Nachricht (rückwirkend eingetragener Austritt, erster Lauf mit Bestandsdaten), ist das Löschdatum der Tag der
  Nachricht + 1 Monat.

### 5.3 Löschen

- **Automatisch:** Ein nächtlicher Job löscht vorgemerkte Personen am Löschdatum.
- **Auf Wunsch:** „Person löschen“ im Menü „Weitere Aktionen“ der Personenseite, nur für Vereinsleiter und
  Vereinsadministratoren *(Festlegung des Builders: nur der Verein legt Personen an, also löscht auch nur er)*, auch
  bei aktiven Personen (Festlegung des Maintainers). Eine Bestätigungsseite nennt, was verschwindet (Mitgliedschaften,
  Rollen, Benutzer, Teilnahmen, Abrechnungen mit Zahl, Nachweise, Einwilligungen …) und warnt als
  `alert alert-soft alert-error` vor Aktivem: Mitgliedschaft, Rollen, feste Einteilung in Zeitplänen (mit Namen der
  Zeitpläne), Vertretungen (die vertretenen Kinder bleiben, verlieren aber diesen Vertreter). Wer danach keinen Grund
  für die Speicherung mehr hat (z. B. ein Vertreter), wird nach 5.2 vorgemerkt. Eigene Person und Personen mit
  der Rolle Vereinsadministrator, wenn es der letzte ist, sind ausgeschlossen.
- **Löschsperre:** Solange eine Abrechnung der Person eingereicht und nicht freigegeben ist, und nach ihrer Freigabe
  noch bis zum Ende des Folgemonats (damit die Kasse den Monat exportieren kann), wird nicht gelöscht – weder
  automatisch noch auf Wunsch. Liste, Personenseite und Bestätigungsseite zeigen dann „Löschung wartet bis TT.MM.JJJJ
  (Abrechnung)“ bzw. „… auf Freigabe einer Abrechnung“. Eine zurückgegebene Abrechnung sperrt nicht. Der nächste Lauf
  nach Ablauf der Sperre löscht. Andere Apps können weitere Sperren anmelden.
- **Was mitgelöscht wird:** alles, was an der Person hängt – Mitgliedschaften, Zeiträume, Abteilungsfelder, Rollen,
  Vertretungen (in beide Richtungen), Benutzer mit Geräten und Passkeys, Einladungen, Teilnahmen, Favoriten,
  Kalender-Abos, Gastdaten, Abrechnungen mit Zeilen, Stundensätze, Erklärungen, Nachweise mit Anhängen (Dateien
  werden mitgelöscht), Einwilligungen, Push-Abos. Fremdschlüssel von Abrechnungen und Sätzen auf die Person werden
  dafür `CASCADE` (Migration).
- Erst danach gelöschte Dateien: Anhänge der Nachweise; sie verschwinden, nachdem die Transaktion durch ist.
- **Protokoll:** Alle Einträge zur Person werden gelöscht. Es bleibt ein Eintrag „Person gelöscht (Grund)“ mit der
  internen Nummer, ohne Namen; er verschwindet nach einem Jahr wie alle Einträge. Gründe: „3 Monate nach Wegfall des
  Grundes für die Speicherung“, „Gast 90 Tage ohne Termin“, „auf Wunsch“ (mit handelnder Person).
- Wurde ein Benutzer gelöscht, der Handelnder in fremden Einträgen war, steht dort „gelöschter Benutzer“.
- **Namen in Datensätzen anderer bleiben** *(Festlegung des Builders)*: wer eine Abrechnung freigegeben, einen Nachweis
  geprüft, eine Erklärung oder Einwilligung erfasst hat, und der Name der erziehungsberechtigten Person an einer
  Einwilligung sind Belege der Daten einer anderen Person und bleiben mit deren Daten; ebenso Protokolltexte unter
  der Nummer einer anderen Person bis zu deren Ablauf nach einem Jahr. Als bewusste Ausnahme im ADR.
- **CSV-Import** legt ausgetretene Personen nie neu an (nur ohne Austritt oder mit Austritt in der Zukunft), damit
  Gelöschte nicht wiederkommen. Bestehende Personen bekommen den Austritt wie bisher.

### 5.4 Benutzer

- Ein Benutzer gehört zu genau einer Person (1:1) und verschwindet mit ihr.
- **Deaktivierte Benutzer** bleiben, solange ihre Person getragen ist *(Festlegung des Builders: Gesamtentwurf 5.6
  „deaktivierter Benutzer ohne andere Rolle“ ist damit über 5.1 und 5.2 abgedeckt; ein Benutzer allein trägt nicht,
  also wird die Person ohne anderen Grund vorgemerkt und nach 3 Monaten gelöscht)*.
- Wer gelöscht wird und einen Benutzer hatte, bekommt eine Mail an die Adresse des Benutzers mit dem Grund (direkt per
  Mail).
- Der letzte Vereinsadministrator wird nie automatisch gelöscht; trägt ihn nichts anderes, bleibt die Rolle
  Vereinsadministrator ohnehin tragend (5.1).

### 5.5 Volljährigkeit

- **Vorankündigung:** einen Monat vor dem 18. Geburtstag (gleicher Kalendertag, sonst Monatsletzter) eine Nachricht an
  die Vertreter (über `notify_person`): „<Name> wird am TT.MM. volljährig. Danach kannst du nicht mehr für <Name>
  handeln.“ Hat die Person noch keinen eigenen Benutzer, steht dabei, dass sie eingeladen werden kann, und von wem
  (Abteilung bzw. Verein). Einmal je Person und Jahr (Schlüssel), mit Nachholen bis 7 Tage, wie beim Hinweis zum
  Geburtstag aus Etappe 4b.
- **Am 18. Geburtstag (Ortszeit):** der tägliche Job löst alle Vertretungen der Person (protokolliert als
  „automatisch: volljährig“). Ohne Geburtsdatum endet nichts.
- Danach greift 5.1/5.2 für die Vertreter: Trägt einen Vertreter nichts mehr, wird er vorgemerkt (3 Monate, mit Mail).
- Einwilligungen der Vertreter gelten weiter (Etappe 4b); der Hinweis „Prüfe deine Einwilligungen“ bleibt, wie er
  ist.

### 5.6 Auskunft

- **Wo:** „Meine Daten“ → „Auskunft“ für die eigene Person und jede vertretene Person (nicht volljährig). Seite zum
  Lesen, dazu „Als PDF“ und „Als JSON“ (maschinenlesbar, Art. 20).
- **Für andere:** Vereinsleiter und Vereinsadministratoren laden die Auskunft für jede Person (für Anfragen per Post
  oder Mail). Abteilungen nicht *(Festlegung des Builders: die Auskunft enthält Daten aller Abteilungen und
  Veranstalter; eine Abteilung sähe sonst Fremdes)*.
- **Inhalt**, in festen Abschnitten:
  - Person (Stammdaten), Vereinsmitgliedschaft, Abteilungszeiträume und Abteilungsfelder, Rollen, Vertretungen (wer
    vertritt wen);
  - Benutzer (E-Mail, angelegt, zuletzt angemeldet, deaktiviert, Namen der Passkeys, bekannte Geräte, Einstellungen
    zu Push-Benachrichtigungen), offene Einladungen;
  - die angemeldeten Teile der anderen Apps: Veranstaltungen (Teilnahmen, Favoriten, Kalender-Abos, Gastdaten),
    Abrechnungen und Stundensätze, Erklärungen, Nachweise und Einwilligungen;
  - Protokolleinträge zur Person (Zeitpunkt, Bereich, Text, handelnde Person bzw. „automatisch“). Nicht, was die
    Person selbst bei anderen geändert hat.
  - Löschung vorgemerkt (Datum, Grund), falls ja.
- **Ohne** Geheimnisse (siehe Anti-Ziele) und ohne Dateiinhalte (Anhänge nur mit Name und Datum).
- **PDF:** mit fpdf2 wie bei der Abrechnung, Abschnitte als Überschriften, Listen als Tabellen, Kopf mit Vereinsname
  und Erstellungszeitpunkt.
- Abruf wird protokolliert („Auskunft abgerufen“, bei anderen mit handelnder Person) *(Festlegung des Builders:
  sonst nicht nachvollziehbar, wer die Daten einer Person exportiert hat)*.

### 5.7 Fristen (Übersicht)

| Was | Frist |
|---|---|
| Person ohne Grund für die Speicherung | 3 Monate nach dem Wegfall (Mail beim Vormerken) |
| Gast | 90 Tage nach dem letzten Termin, unbestätigte nach 24 Stunden (Etappe 2) |
| Vertretung | endet am 18. Geburtstag (Vorankündigung einen Monat vorher) |
| Abrechnungen, Stundensätze | mit der Person; Löschung wartet auf Freigabe eingereichter Abrechnungen |
| Erklärungen, Nachweise, Einwilligungen | eigene Fristen (Etappe 4), spätestens mit der Person |
| Änderungsprotokoll | 1 Jahr |
| Backups | nach ihrer eigenen Aufbewahrung (Betrieb) |

## 6. Hilfe und Betrieb

- **Hilfe:** neues Kapitel „Datenschutz“ (Auskunft, Löschen, Fristen, Volljährigkeit) für alle; „Meine Daten“ und
  Personenverwaltung ergänzen; zum Abschluss alle Kapitel gegen die heutigen Seiten durchsehen (Texte wörtlich aus den
  Templates, Screenshots neu).
- **Betrieb (`docs/betrieb.md`):** Fristen-Tabelle, Backups (was drin ist, wie lange, Wiederherstellen), Checkliste
  zur Inbetriebnahme (Einrichtung, Mail-Versand, Branding, Abteilungen, CSV-Import, Datenschutzhinweis, erste
  Einladungen), Hinweis, dass die Kasse die Abrechnungsbelege aufbewahrt und bis zum Ende des Monats nach der
  Freigabe exportiert haben sollte.
- **ADR 0018** „Datenschutz: Auskunft und Löschen“.

## 7. Technischer Rahmen

- Neue App `portal.privacy` (Services `export.py`, `deletion.py`, `lifecycle.py`; Rechte in `rights.py` bzw. über
  `people.rights`).
- Registrierungen in `privacy`, an die sich andere Apps in `AppConfig.ready` hängen: Teile der Auskunft
  (`register_export`; die bestehenden Teile aus `events.services.register_export` werden übernommen oder
  weitergereicht), Löschsperren (`register_hold`, liefert Personen mit Sperre und einen Text), Aufräumen vor dem
  Löschen (`register_before_delete`, z. B. Dateien merken).
- Jobs über `register_daily`: Vormerkungen pflegen, Vertretungen lösen, Vorankündigungen, Löschen. Kurze Transaktionen
  je Person.
- Alle Löschungen über `privacy.deletion.delete_person(person, by, reason)`; der Gast-Löschjob aus Etappe 2 bleibt,
  wie er ist (`events` importiert `privacy` nicht) *(Festlegung des Builders)*.
- Auskunft und Löschen protokolliert mit `portal.core.audit.log`.
- Neue Seiten in `e2e/pages.spec.ts` mit axe; E2E: Auskunft herunterladen, Person löschen mit Bestätigungsseite.

## 8. Dem Builder überlassen

Datenmodell im Detail (Feld für den Wegfall, Mail-Merker), genaue Abschnitte und Spalten im PDF, Texte der Mails,
Reihenfolge der Jobs, wie die Auskunftsteile aus `events` übergehen, Aufteilung in Teil-PRs.
