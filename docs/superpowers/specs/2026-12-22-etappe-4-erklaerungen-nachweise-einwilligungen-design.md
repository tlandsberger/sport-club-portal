# Etappe 4 – Erklärungen, Nachweise und Einwilligungen

- Stand: 2026-12-22
- Bezug: Gesamtentwurf `2026-12-20-vereinsportal-design.md` (5.4 Vertretung, 5.6 Löschen, 6.2 Rechte, 10), Etappe 2
  (Termine, Funktionen, Gäste), Etappe 3 (Freibetrag, Freigaberegeln)

## 1. Zweck

Übungsleiter geben **Erklärungen** ab (z. B. Ehrenkodex, Übungsleiterpauschale) und legen **Nachweise** vor (z. B.
erweitertes Führungszeugnis, Lizenz, Erste-Hilfe-Kurs). Leiter prüfen Nachweise. Personen bzw. ihre Vertreter erteilen
oder widerrufen **Einwilligungen** (z. B. Fotos, Veröffentlichung, Weitergabe an einen Verband). Das Portal erinnert,
bevor etwas fehlt oder abläuft, und löscht nach festen Fristen. Bisher lief das auf Papier, verstreut und ohne
Erinnerung.

**Erfolg:** Ein Übungsleiter sieht auf einer Seite, was fehlt, bald abläuft und gültig ist, und erledigt es dort. Ein
Leiter sieht je Vorlage den Stand aller Betroffenen und prüft offene Nachweise in einer Liste. Eine Person sieht und
ändert ihre Einwilligungen unter „Meine Daten“, Eltern auch für ihre Kinder.

**Nicht-Ziele:** Einwilligungen am Termin oder in der Teilnehmerliste anzeigen (später, eigene Entscheidung des
Maintainers), harte Sperren, rechtliche Beratung, mitgelieferte Vorlagentexte, Auszahlung oder Steuerprüfung der
Pauschale.

**Anti-Ziele:**
- Nie eine Kopie oder Inhalte des Führungszeugnisses speichern.
- Kein Text einer Vorlage wird in eine Antwort kopiert; eine beantwortete Version ändert sich nie.
- Administratoren prüfen nie einen Nachweis.
- Wer nicht geantwortet hat, gilt nie als „eingewilligt“.

## 2. Festlegungen des Maintainers (22.12.2026)

- Umfang wie Gesamtentwurf Abschnitt 10, **Einwilligungen gehören dazu**.
- Einwilligungen sind **nicht auf Fotos beschränkt**; der Zweck steht im Text der Vorlage.
- **Am Termin sind Einwilligungen nicht einsehbar** (folgt gegebenenfalls später).
- Wird ein Kind volljährig, **gilt die Einwilligung der Vertreter weiter**; die Person bekommt einen Hinweis, ihre
  Einwilligungen selbst zu bestätigen oder zu widerrufen.
- **Kein Kopieren des Textes:** Vorlagen haben fortlaufend nummerierte Versionen; Antworten verweisen auf die Version.
  Gilt für Erklärungen und Einwilligungen gleichermaßen.
- **Weg 1:** eine App mit gemeinsamen Vorlagen und drei Arten von Antworten.
- Vorschlag vom 22.12.2026 angenommen: Hinweise statt Sperren, Führungszeugnis nur als Vermerk, Aufbewahrungsfristen
  wie unten, Prüfen nur durch Leiter.

## 3. Ansätze

| Ansatz | Bewertung |
|---|---|
| **Eine App, gemeinsame Vorlagen mit Versionen, Zielgruppen und Erinnerungen; drei Antwortarten (Erklärung, Einwilligung, Nachweis)** | **Gewählt.** Gemeinsames einmal, eigene Regeln je Art (Turnus; Ja/Nein und Widerruf; Prüfung, Anhang, Gültigkeit). |
| Eine Tabelle für alle Antworten | Am wenigsten Modelle, aber Prüfung, Widerruf, Anhänge und Löschfristen vermischen sich. |
| Zwei getrennte Bereiche (Übungsleiter-Themen, Einwilligungen) | Fachlich sauber getrennt, aber Vorlagen, Versionen, Zielgruppen und Erinnerungen doppelt. |

## 4. Begriffe

„Vorlage“, „Version“, „Erklärung“ (abgeben), „Nachweis“ (einreichen, prüfen, annehmen, ablehnen, gültig bis),
„Einwilligung“ (einwilligen, ablehnen, widerrufen, „auf Papier erfasst“), „Führungszeugnis“ (Vermerk, eingesehen),
„Übungsleiterpauschale“, „Meine Nachweise“, „Vier-Augen-Prinzip“. Die Erinnerungen sind „Erinnerungen“, die
Hinweise beim Einteilen und Einreichen „Hinweise“.

## 5. Fachliche Regeln

### 5.1 Vorlagen und Versionen

- **Veranstalter-Bezug:** vereinsweit oder je Abteilung (wie Funktionen und Sätze).
- **Art:** Erklärung, Einwilligung oder Nachweis.
- **Felder:** Name, aktiv, Zielgruppe (5.2), Erinnerungsvorlauf in Tagen.
  - Erklärung: Turnus „einmalig“ oder „je Kalenderjahr“.
  - Nachweis: Gültigkeit in Monaten oder unbefristet; Anhang erlaubt ja/nein; Vier-Augen-Prinzip ja/nein.
  - Merkmal (nur im Code bekannt, höchstens eine aktive Vorlage je Merkmal und Veranstalter): „Führungszeugnis“ (nur
    Nachweis, nie Anhang, **nur als Vereinsvorlage**, also höchstens eine im Portal – *Festlegung des Builders*, damit
    ein Vermerk je Person eindeutig ist) und „Übungsleiterpauschale“ (nur Erklärung je Kalenderjahr, zeigt den Freibetrag aus
    Etappe 3).
- **Versionen:** fortlaufend nummeriert je Vorlage (1, 2, 3 …) mit Text. Eine Version mit mindestens einer Antwort ist
  unveränderlich und nicht löschbar. Eine neue Version entsteht durch „Neue Version“. Bei Einwilligungen und Erklärungen
  gibt der Speichernde an, ob sich der **Zweck bzw. Inhalt geändert** hat: dann müssen Betroffene neu antworten,
  sonst gilt die bisherige Antwort weiter. Bei Nachweisen bleibt eine Prüfung gültig.
- **Pflege:** Leiter und Administratoren des Veranstalters (Vereinsvorlagen: Vereinsleiter und Vereinsadministrator).
  Alles protokolliert.
- **Keine mitgelieferten Vorlagen.** Ohne aktive Vorlage verlangt das Portal nichts.

### 5.2 Wer gefragt wird

Zielgruppe der Vorlage, Mehrfachauswahl:
- **Übungsleiter:** Personen mit Rolle Übungsleiter beim Veranstalter (vereinsweit: bei irgendeinem Veranstalter) oder
  mit einer Funktion an einem nicht abgesagten Termin dieses Veranstalters in den letzten 12 Monaten oder fest
  eingeteilt in einem laufenden Zeitplan.
- **Vereinsmitglieder** (aktive Vereinsmitgliedschaft) – nur bei Vereinsvorlagen.
- **Abteilungsmitglieder** (aktiver Zeitraum in der Abteilung; vereinsweit: in irgendeiner).
- **Gäste** (Rolle Gast beim Veranstalter; vereinsweit: bei irgendeinem).
Erklärungen und Nachweise sind für Übungsleiter gedacht; die Auswahl ist dort auf Übungsleiter beschränkt.

### 5.3 Erklärungen

- Abgeben per Knopf nach dem Lesen der aktuellen Version, durch die Person oder ihren Vertreter. Gespeichert: Person,
  Version, Bezugsjahr (bei „je Kalenderjahr“), Zeitpunkt, abgebender Benutzer (mit Name als Schnappschuss), Weg
  (Portal / auf Papier erfasst durch Leiter mit Name).
- Nicht bearbeitbar, nicht zurücknehmbar (eine falsche Erfassung löscht ein Leiter mit Protokoll).
- Bestätigung per Mail an die Person bzw. ihre Vertreter (Belegcharakter).
- Übungsleiterpauschale: auf der Seite „Bisher abgerechnet X € von Y €“ (Etappe 3).

### 5.4 Einwilligungen

- Einwilligen oder ablehnen durch die volljährige Person selbst; bei Minderjährigen durch ihre Vertreter (Gesamtentwurf
  5.4). **Bei Gästen über die Gast-Seite** (Etappe 2) *(Festlegung des Maintainers, 22.12.2026)*: volljährige Gäste per
  Klick; für minderjährige Gäste nur mit Eingabe des Namens der erziehungsberechtigten Person, der mit dem Eintrag
  gespeichert wird. Leiter können auch hier auf Papier erfassen.
- Gespeichert wird je Vorgang ein Eintrag: Person, Vorlage, Version, Ja/Nein, Zeitpunkt, Benutzer (Name als
  Schnappschuss), Weg (Portal / Gast-Seite / auf Papier erfasst durch …). Der jüngste Eintrag ist der Stand; ein
  **Widerruf** ist ein neuer Eintrag „Nein“ und gilt ab sofort.
- **Ohne Eintrag** oder wenn eine neuere Version mit geändertem Zweck vorliegt: „nicht eingewilligt“ (offen).
- **Papier:** Leiter und Administratoren des Veranstalters erfassen Einwilligung oder Widerruf nachträglich.
- **Volljährigkeit:** Einwilligungen der Vertreter gelten weiter. Am 18. Geburtstag bekommt die Person (sofern sie einen
  Benutzer hat) einen Hinweis „Prüfe deine Einwilligungen“; danach entscheidet sie selbst, Vertreter nicht mehr.
- **Wer für wen antwortet** *(Festlegung des Builders)*: Wer einen eigenen aktiven Benutzer hat und nicht bekannt
  minderjährig ist (volljährig oder ohne Geburtsdatum), antwortet selbst. Für Minderjährige und für Personen ohne eigenen
  Benutzer (solange die Vertretung besteht – ihr Ende regelt Etappe 5) antworten die Vertreter. Erinnerungen und
  Bestätigungen gehen an dieselben Personen.
- **Einsehen:** Person und Vertreter den eigenen Stand (Meine Daten); Leiter und Administratoren des Veranstalters eine
  Übersicht je Vorlage für die Personen ihres Bereichs (nur lesend, außer Papier). Übungsleiter sehen nichts; die
  Teilnehmerliste bleibt unverändert.

### 5.5 Nachweise

- Einreichen durch die Person oder ihren Vertreter, oder direkt durch einen Prüfer (direkte Erfassung zählt als dessen
  Prüfung, beim Vier-Augen-Prinzip als erste; Administratoren erfassen keine Nachweise – *Festlegung des Builders*): Ausstellungs- bzw. Prüfdatum,
  bei erlaubtem Anhang eine Datei (PDF/JPG/PNG, bis 10 MB, wie Etappe 2b, nur über Views mit Rechteprüfung, Ablage unter
  `uploads/nachweise/`).
- **Gültig bis** = Ausstellungsdatum + Gültigkeit (unbefristet: kein Ende).
- **Prüfen:** annehmen oder ablehnen (Ablehnung mit Begründung, außer beim Führungszeugnis). Mit Vier-Augen-Prinzip
  braucht die Annahme zwei verschiedene Prüfer; die eigene Prüfung zählt nie als zweite.
- **Wer prüft:** Nachweise zu Vereinsvorlagen: Vereinsleiter oder Abteilungsleiter einer Abteilung, in der die Person
  Übungsleiter ist. Zu Abteilungsvorlagen: Abteilungsleiter der Abteilung (und Vereinsleiter). Administratoren nie.
  Eigene Nachweise und die vertretener Personen wie eigene Abrechnungen (`people.rights.can_approve`-Regel, Etappe 3);
  das Vier-Augen-Prinzip bleibt davon unberührt.
- **Führungszeugnis:** Der Übungsleiter meldet „zur Einsicht vorgelegt“ mit Ausstellungsdatum, oder ein Leiter erfasst
  direkt. Der Prüfer bestätigt „eingesehen am … · kein einschlägiger Eintrag“. Gespeichert wird nur dieser Vermerk, nie
  ein Anhang (technisch ausgeschlossen). Höchstens ein bestätigter Vermerk je Person; ein neuer löscht den alten.
  „Nicht bestätigen“ speichert keinen Grund: die Meldung wird gelöscht, das Protokoll vermerkt nur die Ablehnung, die
  Person bekommt einen festen Text mit der Bitte, die Leitung anzusprechen.

### 5.6 Hinweise, Übersicht, Erinnerungen

- **„Meine Nachweise“** (Übungsleiter und Vertreter von Übungsleitern): je Person offene, bald ablaufende und gültige
  Erklärungen und Nachweise mit Aktion.
- **„Einwilligungen“** unter „Meine Daten“ für jede Person, die von einer aktiven Einwilligungsvorlage betroffen ist.
- **Übersicht für Leiter und Administratoren** je Veranstalter: Vorlagen mit Zahlen (offen, läuft ab, gültig bzw.
  eingewilligt, abgelehnt, offen) und je Vorlage die Personen mit Stand; **Prüfliste** offener Nachweise für Prüfer.
- **Hinweise statt Sperren:** beim Einteilen eines Übungsleiters und beim Einreichen einer Abrechnung erscheint ein
  Hinweis, wenn eine Erklärung oder ein Nachweis des Veranstalters fehlt oder abgelaufen ist (über Registrierungen in
  `events` und `billing`; diese kennen die neue App nicht). Beim Einteilen sehen den Hinweis mit Namen der fehlenden
  Vorlagen nur Leiter und Administratoren des Veranstalters; beim Einreichen nur die Person bzw. ihr Vertreter
  *(Festlegung des Builders, damit Kollegen den Stand nicht erfahren)*.
- **Erinnerungen** über `notify`/`notify_person`, einmal am Tag zwischen 9 und 20 Uhr: fehlend (je Vorlage, Person und
  Monat einmal), bald ablaufend (Vorlauf der Vorlage, je Frist einmal), Einwilligung nach Zweckänderung offen (einmal je
  Version). Leiter bekommen montags eine Sammelnachricht über offene Prüfungen und fehlende Nachweise ihres Bereichs.

### 5.7 Aufbewahrung und Datenschutz

- **Ende der Tätigkeit** *(Festlegung des Builders)*: der letzte Tag, an dem die Person nach 5.2 Übungsleiter war –
  bei irgendeinem Veranstalter, insgesamt. Ein täglicher Job hält je Person „zuletzt Übungsleiter am“ fest, weil Rollen
  beim Entziehen gelöscht werden.
- Täglicher Löschjob:
  - Erklärungen zur Übungsleiterpauschale: 10 Jahre nach Ende des Bezugsjahres.
  - Andere Erklärungen: 3 Jahre nach Ende der Tätigkeit als Übungsleiter bzw. nach Ablösung durch eine neuere Abgabe.
  - Nachweise: abgelaufene 3 Jahre nach Ablauf; unbefristete und nicht geprüfte 3 Jahre nach Ende der Tätigkeit;
    Anhänge mit dem Datensatz.
  - Abgelehnte Nachweise: 3 Jahre nach der Ablehnung, spätestens 3 Jahre nach Ende der Tätigkeit *(Festlegung des
    Builders)*.
  - Führungszeugnis-Einträge (bestätigt, gemeldet oder abgelehnt): 3 Monate nach Ende der Tätigkeit (wird die Person
    vorher wieder Übungsleiter, entfällt es).
  - Einwilligungen: abgelöste und widerrufene Einträge 3 Jahre nach Widerruf bzw. Ablösung; der aktuelle Stand bleibt,
    solange die Person existiert.
- Löschen der Person nimmt alles mit (Etappe 5 regelt die allgemeine Löschung). **Einwilligungen binden Gäste nicht:**
  Der Gast-Löschjob nach 90 Tagen löscht sie mit *(Festlegung des Maintainers, 22.12.2026)*. *(Festlegung des Builders: Antworten hängen per CASCADE an der Person, Versionen per
  PROTECT an der Vorlage.)*
- Audit für Vorlagen, Versionen, Abgaben, Einwilligungen, Papiererfassung, Prüfungen, Löschungen (ohne Ablehnungsgründe
  beim Führungszeugnis, ohne Anhangsinhalte); Auskunft über `register_export`.

## 6. Technischer Rahmen

- Neue App `portal.compliance` (Modelle, `services.py`, `rights.py`, `notices.py`, `retention.py`, Views, Templates,
  Tests, Admin nur lesend für Antworten).
- Anbindung über vorhandene bzw. neue Registrierungen: `events` (Hinweis beim Einteilen, Personenbindung für
  Gast-Löschjob, Gast-Seite: Einwilligungen von Gästen), `billing` (Hinweis beim Einreichen), `people` (Abschnitt
  „Einwilligungen“ unter „Meine Daten“, Auskunft). Keine bestehende App importiert `compliance`.
- Hilfe: neues Kapitel „Erklärungen, Nachweise und Einwilligungen“, Anpassungen in Übungsleiter, Meine Daten,
  Verein/Abteilungen; Screenshots. ADR 0016.
- Umfang groß: Umsetzung in zwei PRs, **4a** (Vorlagen, Versionen, Zielgruppen, Erklärungen, Nachweise,
  Führungszeugnis, Prüfung, Hinweise, Erinnerungen, Aufbewahrung) und **4b** (Einwilligungen inkl. Gast-Seite,
  Volljährigkeit, Übersicht, Aufbewahrung). *(Festlegung des Builders.)*

## 7. Dem Builder überlassen

Datenmodell im Detail, Aufteilung der Aufgaben, Seitengestaltung im Rahmen der Regeln, Texte der Nachrichten,
Abfrageoptimierung, genaue Uhrzeiten der Jobs.
