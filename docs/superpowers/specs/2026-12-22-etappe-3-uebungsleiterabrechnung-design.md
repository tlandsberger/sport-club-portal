# Etappe 3 – Übungsleiterabrechnung

- Stand: 2026-12-22
- Bezug: Gesamtentwurf `2026-12-20-vereinsportal-design.md` (Abschnitte 6.2, 9, 9.1, 10, 12), Etappe 2
  `2026-12-21-etappe-2-veranstaltungen-design.md` (6.6 Stunden und Sperre)

## 1. Zweck

Übungsleiter rechnen ihre bestätigten Stunden je Monat und Veranstalter ab. Die Leiter des Veranstalters prüfen und
geben frei. Ausgezahlt wird außerhalb des Portals. Das PDF ist die Ablage für den Verein und die Unterlagen des
Übungsleiters, die Freigabe selbst ist im Portal protokolliert.

**Erfolg:** Ein Übungsleiter sieht jederzeit, was offen, eingereicht und freigegeben ist, und reicht mit einem Klick ein.
Ein Leiter prüft einen Monat in einer Ansicht, erkennt Unplausibles vor der Freigabe und hat danach ein PDF und eine
CSV. Fehlende Stundensätze fallen auf, bevor jemand einen Termin übernimmt.

**Nicht-Ziele:** Auszahlung, Buchhaltung, Überwachung der Übungsleiterpauschale (nur Anzeige des Freibetrags), Löschfristen
für Abrechnungen (Etappe 5), Erklärungen und Nachweise (Etappe 4).

**Anti-Ziele:**
- Ein vergessener Satz darf nie still mit einem anderen Betrag abgerechnet werden.
- Wer Beträge festlegt oder freigibt, darf nie ein Administrator sein.
- Niemand gibt seine eigene Abrechnung frei, außer mit der Einstellung an der Rolle Abteilungsleiter, und dann sichtbar.
- Eine eingereichte Abrechnung ändert sich nicht, wenn danach Sätze, Termine oder Funktionen geändert werden.

## 2. Festlegungen des Maintainers

- Umfang wie im Gesamtentwurf Abschnitt 9 und 9.1, zusammen mit dem Vorschlag vom 22.12.2026 („Ja, das passt so“).
- **Stundensätze pflegen nur Leiter:** Abteilungsleiter für ihre Abteilung, Vereinsleiter für alle Veranstalter.
  Administratoren nicht. *(Vorschlag „nur Leiter“, mit dem Gesamtvorschlag angenommen.)*
- **Eigener Satz wie eigene Freigabe** (5.1).
- **„Meine Abrechnung“ ersetzt „Meine Stunden“.**
- **Frist** und **Freibetrag** sind Vereinseinstellungen (Gesamtentwurf: Fristen sind Vereinsinhalte).

## 3. Ansätze

| Ansatz | Bewertung |
|---|---|
| **Eigene App `portal.billing`, angedockt über die Registrierungen von `portal.events` (Sperre, Funktionsprüfung)** | **Gewählt.** Hält `events` frei von Geld, entspricht dem Muster der bisherigen Etappen (Registrierung statt Import) und der Regel „eine App pro Fachbereich“. |
| Abrechnung als Teil von `portal.events` | Weniger Schnittstellen, aber `events` würde Sätze, Freigaben und PDF tragen; die Sperre wäre keine echte Grenze mehr. |
| Nur Export der bestätigten Stunden, Freigabe außerhalb | Kleiner, verfehlt aber den Zweck (Freigabe im Portal, kein Papier). |

## 4. Begriffe

„Abrechnung“, „Stundensatz“ (kurz „Satz“), „Einreichen“, „Freigeben“, „Zurückgeben“, „Korrigierte Abrechnung“,
„Frist“, „verspätet“, „Freibetrag“, „Meine Abrechnung“, „Tätigkeitsnachweis Übungsleiter“ (Titel des PDF).
Funktionen am Termin heißen weiter „Funktion“ (Etappe 2), auch im PDF (der Gesamtentwurf schreibt dort noch „Rolle“).

## 5. Fachliche Regeln

### 5.1 Stundensätze

- Ein Satz gilt je **Person, Funktion und „gültig ab“** (Datum). Die Funktion gehört zu einem Veranstalter (Etappe 2),
  damit gilt der Satz je Veranstalter. Betrag in Euro mit zwei Nachkommastellen, größer als null.
- Es gilt der Satz, dessen „gültig ab“ am Termintag der jüngste ist. Kein Grundsatz, kein Satz je Funktion für alle.
- Nur für **abrechnungsrelevante** Funktionen.
- **Pflege:** Seite „Stundensätze“ unter der Abteilung bzw. dem Verein. Zeigt je Übungsleiter (Personen mit Rolle
  Übungsleiter beim Veranstalter, dazu Personen mit Satz) und abrechnungsrelevanter Funktion den heute gültigen Satz,
  einen künftigen Satz und den Verlauf. Neuer Satz = neue Zeile mit „gültig ab“. Ein Satz lässt sich löschen, solange
  keine eingereichte Abrechnung ihn nutzt; ändern nur durch einen neuen Satz.
- Rechte: Abteilungsleiter für Funktionen ihrer Abteilung, Vereinsleiter für alle. Administratoren nicht, auch nicht
  über die technische Verwaltung (dort nur lesend).
- **Eigener Satz** *(Festlegung des Maintainers, 22.12.2026)*: Den eigenen Satz und den Satz einer Person, die er
  vertritt, pflegt ein Leiter nur mit der Einstellung „Darf eigene Abrechnungen freigeben“ an seiner Rolle
  Abteilungsleiter in dieser Abteilung (Protokollvermerk „eigener Satz“). Sonst pflegt ihn ein anderer Abteilungsleiter
  oder ein Vereinsleiter; Vereinsleiter pflegen ihren eigenen Satz nie. Kann es niemand, zeigt „Stundensätze“ das bei
  der Person an.
- **Funktion nur mit Satz:** Eine abrechnungsrelevante Funktion kann nur übernehmen, wer am Termintag (bei
  Zeitplänen und neuen Veranstaltungen: heute) dafür einen Satz hat. Ohne Satz bietet der Termin die Funktion nicht an,
  Eintragen, Übertragen, Vertreten und feste Einteilung lehnen sie mit Hinweis auf „Stundensätze“ ab. Bestehende
  Einteilungen bleiben. Umgesetzt über eine neue Registrierung in `portal.events` (`register_function_check`), die
  `trainers.function_unavailable` abfragt; `events` kennt die Sätze nicht.
- **Feste Einteilung im Zeitplan** *(Festlegung des Builders)*: Die Prüfung gilt auch beim Erzeugen neuer Termine
  (`trainers.available_schedule_trainers`) und beim Anlegen einer festen Einteilung. Wer am Termintag keinen Satz hat,
  wird an diesem Termin nicht eingeteilt; der Termin zeigt dann wie bisher „Übungsleiter fehlt“. Eine Übergangsregel
  braucht es nicht, weil es noch keinen Betrieb gibt.

### 5.2 Abrechnung

- **Eine Abrechnung je Person, Monat und Veranstalter** (Abteilung oder Verein).
- Ein offener Monat ist kein Datensatz: Er wird aus den bestätigten Teilnahmen mit abrechnungsrelevanter Funktion
  berechnet (Termin im Monat, Termin nicht abgesagt oder vor der Absage bestätigt – wie Etappe 2 es erlaubt, Status
  angemeldet, Stunden bestätigt).
- **Einreichen** ab dem Ersten des Folgemonats, durch die Person selbst oder ihren Vertreter (wie Stunden bestätigen).
  Voraussetzungen: mindestens eine bestätigte Zeile, jede Zeile hat einen Satz am Termintag (sonst nennt das Portal die
  Funktionen und Termine ohne Satz), keine unbestätigten vergangenen Einsätze in diesem Monat bei diesem Veranstalter
  (sonst Hinweis „Noch bestätigen“ mit Liste; einreichen erst danach).
- Beim Einreichen entsteht ein **Schnappschuss** je Zeile: Datum, Uhrzeit, Veranstaltung, Funktion, Minuten, Satz,
  Betrag (kaufmännisch auf Cent gerundet, `Decimal`). Spätere Änderungen an Sätzen, Terminen oder Funktionen ändern ihn
  nicht.
- Die Abrechnung vermerkt **wer eingereicht hat** (Benutzer) und in welcher Eigenschaft („selbst“ oder „Vertreter“).
- **Sperre:** Solange eine Abrechnung eingereicht oder freigegeben ist, ist **der ganze Monat dieser Person bei diesem
  Veranstalter** gesperrt: ihre Teilnahmen mit Funktion lassen sich nicht ändern (Funktion, Zeit, Stunden, Bestätigung
  zurücknehmen), und sie lässt sich an Terminen dieses Monats nicht neu mit einer abrechnungsrelevanten Funktion
  einteilen, übertragen oder bestätigen. Der Hinweis lautet sinngemäß „Die Abrechnung für diesen Monat ist eingereicht.
  Zum Nachtragen muss sie zurückgegeben werden.“ Umgesetzt über `events.locks.register_lock` (die Prüfung bekommt auch
  noch nicht gespeicherte Teilnahmen). Zurückgegeben = wieder offen. *(Festlegung des Builders: kein Nachtrag als
  zweite Abrechnung, damit es je Person, Monat und Veranstalter genau eine Abrechnung gibt.)*
- **Frist:** Vereinseinstellung „Frist für Abrechnungen“: Tag (1–28) und Zahl der Folgemonate (1–12), z. B. „5. des
  dritten Folgemonats“ (Januar → 5. April). Leer = keine Frist. Nach der Frist lässt sich weiter einreichen; die
  Abrechnung ist dann **verspätet** (entsteht beim ersten Einreichen und bleibt, auch nach Zurückgeben). Wer freigibt,
  entscheidet über die Ausnahme.
- **Status:** eingereicht → freigegeben oder zurückgegeben (Rückmeldung Pflicht) → erneut eingereicht.
- **Korrektur nach Freigabe:** Ein Freigebender kann eine freigegebene Abrechnung mit Rückmeldung zurückgeben (Rückfrage
  vorher, weil das PDF schon weitergegeben sein kann). Die Abrechnung merkt sich das Datum der ersetzten Freigabe; nach
  erneuter Freigabe ist sie „Korrigierte Abrechnung – ersetzt die Freigabe vom TT.MM.JJJJ“.

### 5.3 Freigabe

- Freigeben und Zurückgeben dürfen die **Abteilungsleiter des Veranstalters** und **Vereinsleiter**; bei
  Vereinsveranstaltungen nur Vereinsleiter. Administratoren nie, auch nicht über die technische Verwaltung
  (Gesamtentwurf 6.2). Die Prüfung liegt in den Services, nicht in Views.
- **Eigene Abrechnung:** Eigen ist sie, wenn sie der Person des Freigebenden gehört oder einer Person, die er vertritt.
  Dann nur mit der Einstellung „Darf eigene Abrechnungen freigeben“ an seiner Rolle Abteilungsleiter in dieser
  Abteilung; die Freigabe bekommt den Vermerk „eigene Freigabe“ (Protokoll, Seite, PDF, CSV). Vereinsleiter haben die
  Einstellung nicht; eigene Abrechnungen gibt ein anderer Leiter frei.
- **Niemand kann freigeben:** Die Abrechnung zeigt „Für diese Abrechnung gibt es niemanden, der freigeben darf.“, unter
  „Verein“ steht eine Warnung mit der Zahl solcher Abrechnungen.
- **Prüfansicht:** je Veranstalter und Monat alle eingereichten und freigegebenen Zeilen über alle Übungsleiter, nach
  Termin gruppiert. Markiert: abgesagte Termine, mehr Minuten als der Termin dauert, mehrere Übungsleiter mit derselben
  Funktion am selben Termin, **unterschiedliche Dauern der Übungsleiter am selben Termin** *(Ergänzung des
  Maintainers, 22.12.2026)*. Von dort Abrechnung öffnen, freigeben, zurückgeben.

### 5.4 Ausgabe

- **PDF** je freigegebener Abrechnung, genau wie Gesamtentwurf 9.1 (Hochformat A4, Kopf mit Logo und Name aus dem
  Branding des Veranstalters, „Tätigkeitsnachweis Übungsleiter“, Verein · Abteilung, Monat; Angaben zu Übungsleiter mit
  Mitgliedsnummer, eingereicht von/am, freigegeben am/von mit Vermerk „eigene Freigabe“, „verspätet eingereicht“;
  Korrektur-Hinweis; Übersicht je Funktion und Satz mit Stunden, Satz, Betrag und Summe; Einsätze chronologisch mit
  Datum · Zeit · Veranstaltung · Funktion, ohne Stundenspalte; Fuß mit Erstellungsdatum, Seite X von Y, Kontakt;
  Tabellenkopf wiederholt sich; keine Unterschriftsfelder). `fpdf2` mit eingebauter Schrift (Windows-1252 für Umlaute
  und €). Abrufbar für den Übungsleiter, seine Vertreter und alle, die die Abrechnung freigeben dürfen.
- **CSV** je Monat und Veranstalter mit allen freigegebenen Abrechnungen (Semikolon, UTF-8 mit BOM): eine Zeile je
  Abrechnung mit Person, Mitgliedsnummer, Monat, Stunden, Betrag, eingereicht am/von, freigegeben am/von, eigene
  Freigabe, verspätet, korrigiert, ersetzt Freigabe vom. Für Freigebende des Veranstalters; Vereinsleiter auch über
  alle Veranstalter. Schutz gegen Formeln wie beim Excel-Export (führendes `=`, `+`, `-`, `@` als Text).
- **Freibetrag:** Vereinseinstellung (Betrag, leer = keine Anzeige). „Meine Abrechnung“ zeigt „Bisher abgerechnet
  X € von Y €“: Summe der eingereichten und freigegebenen Abrechnungen der Person im Kalenderjahr über alle Veranstalter.

### 5.5 Oberfläche

- **„Meine Abrechnung“** (ersetzt „Meine Stunden“, gleiche Zielgruppe: Personen mit eigenen oder vertretenen
  Übungsleiter-Einsätzen). Je Person (eigene und vertretene):
  - oben „Noch bestätigen“: vergangene, unbestätigte Einsätze offener Monate (Bestätigen und Anpassen wie bisher);
  - darunter die Monate je Veranstalter, neueste zuerst: Stunden, Betrag, Frist, Status (offen, eingereicht,
    freigegeben, zurückgegeben mit Rückmeldung, verspätet, korrigiert), Einreichen, PDF;
  - Freibetrag-Anzeige, wenn eingestellt.
  Benachrichtigungen und Startseite verlinken künftig hierhin; der alte Pfad leitet weiter.
- **„Abrechnungen“** unter Abteilung bzw. Verein für Freigebende: Monate mit Zahl eingereicht/freigegeben/offen,
  Prüfansicht, CSV. Hauptaktion: Freigeben in der Abrechnung.
- **„Stundensätze“** unter Abteilung bzw. Verein für Leiter.
- **Verein → Allgemein:** Frist und Freibetrag (Vereinsadministrator und Vereinsleiter, wie die übrigen
  Vereinseinstellungen).
- Seiten erweitern `layouts/page.html`, eine Hauptaktion, Weiteres im Menü „Weitere Aktionen“; Rückfragen als
  DaisyUI-Modal mit Server-Fallback ohne JavaScript.

### 5.6 Benachrichtigungen

Über `notify`/`notify_person` (Etappe 2, ADR 0011), je Anlass nur einmal:
- eingereicht → an alle, die freigeben dürfen (ohne die Person selbst);
- freigegeben / zurückgegeben → an die Person und ihre Vertreter (über `recipients`);
- am 1. eines Monats ab 9 Uhr: Erinnerung an offene Abrechnungen des Vormonats mit bestätigten Stunden, und, wenn eine
  Frist eingestellt ist, eine Erinnerung im Monat vor Fristende.

### 5.7 Datenschutz und Protokoll

- Einreichen, Freigeben, Zurückgeben, Korrigieren, Sätze anlegen und löschen, Einstellungen: `audit.log` mit
  `person_id` (bei Sätzen `diff`).
- `export_person` bekommt „Abrechnungen“ (Monat, Veranstalter, Status, Summe, Zeilen) und „Stundensätze“.
- Abrechnungen und Sätze bleiben dauerhaft; Fremdschlüssel auf die Person sind `PROTECT`, Löschfristen kommen mit
  Etappe 5. Personen mit Abrechnung gelten für den Gast-Löschjob als gebunden (sie haben ohnehin einen Benutzer).
- Sichtbar sind Abrechnungen nur für die Person, ihre Vertreter und die Freigebenden des Veranstalters
  (404 für alle anderen, 403 für Sichtbares ohne Recht zur Aktion).

## 6. Technischer Rahmen

- Neue App `portal.billing` mit `models.py` (`HourlyRate`, `Claim`, `ClaimLine`), `services.py` (Monate, Einreichen,
  Freigabe, Sperre, Frist, Summen), `rights.py` (wer sieht, einreicht, freigibt, Sätze pflegt – über
  `portal/people/rights.py`), `pdf.py`, `export.py` (CSV), `notices.py`, Views, Templates, Tests, Admin
  (`PortalAdmin`, Sätze und Abrechnungen nur lesend).
- Vereinseinstellungen am Modell `Club` (Frist-Tag, Frist-Monate, Freibetrag) mit Migration in `portal.club`.
- Anbindung an `portal.events` nur über `locks.register_lock`, das neue `register_function_check` und die
  vorhandenen Services/Modelle; `events` importiert `billing` nicht.
- Hilfe: neues Kapitel „Abrechnung“ (Übungsleiter und Freigebende), Anpassung der Kapitel zu Übungsleitern und
  Verein; Screenshots. ADR 0015 „Übungsleiterabrechnung“.
- Demodaten: Sätze für die Demo-Übungsleiter, ein eingereichter und ein freigegebener Monat.
- E2E: Einreichen, Freigeben, Zurückgeben, PDF und CSV herunterladen, Satz anlegen; axe für alle neuen Seiten.

## 7. Dem Builder überlassen

Datenmodell im Detail, Aufteilung in Aufgaben, Gestaltung der Seiten im Rahmen von 5.5, Layout des PDF im Rahmen von
9.1, Texte der Benachrichtigungen, Abfrageoptimierung.
