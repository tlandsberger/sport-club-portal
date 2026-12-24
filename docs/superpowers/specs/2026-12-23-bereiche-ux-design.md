# Neues Bedienkonzept: Bereiche

- Stand: 2026-12-23
- Bezug: Datenmodell (Person, Abteilung, Verein als Wurzeln), Rechte nach ADR 0004/0006, alle Funktionen der
  Etappen 1–5

## 1. Zweck

Heute vermischt das Portal Aktionen **für sich selbst**, **für eine Abteilung** und **für den Verein**: Das Menü
kennt nur „persönlich“ und „Verwaltung“; für welchen Veranstalter man handelt, wählt erst die einzelne Seite
(z. B. „Stundensätze – Leichtathletik“ mit Wechsler). Wer mehrere Ämter hat, weiß nicht, in welchem Hut er gerade
handelt. Eltern ohne Amt sehen eine Oberfläche, die für Funktionäre gebaut ist.

Das neue Konzept leitet die Navigation aus der Datenstruktur ab: Fast alles gehört zu genau einer der drei Wurzeln
**Person** (bzw. Familie), **Abteilung** oder **Verein**. Jede dieser Wurzeln, in der jemand etwas zu tun hat, wird
ein eigener **Bereich**.

**Erfolg:**
- Eltern ohne Amt sehen ein schlichtes Portal: Termine und Daten ihrer Kinder, nichts von Verwaltung oder Bereichen.
- Wer ein Amt hat, sieht jederzeit, in welchem Bereich er arbeitet, und dort nur dessen Aufgaben.
- Die Startseite zeigt alles, was zu tun ist, aus allen Bereichen, mit Etikett und Weg in den richtigen Bereich.

**Nicht-Ziele:** neue fachliche Funktionen, ein neues visuelles Design (Farben, Schrift, DaisyUI bleiben), andere
Rechte. Die Inhalte der Fachseiten (Listen, Formulare, Prüfansichten) bleiben weitgehend; neu sind Rahmen,
Navigation, Startseite und die persönliche Familienansicht.

**Anti-Ziele:**
- Nie eine Aktion zeigen, ohne dass klar ist, für wen bzw. für welchen Bereich sie gilt.
- Nie ein Begriff wie „Bereich“, „Profil“ oder „Modus“ in der Oberfläche, den man erst lernen muss.
- Keine zusätzliche Komplexität für Personen ohne Amt (keine Umschalter, keine leeren Bereiche).

## 2. Festlegungen des Maintainers (23.12.2026)

- Konzept „Orte entlang der Datenstruktur“ (Ansatz A) mit einer Aufgabenliste auf der Startseite (aus Ansatz B).
- **Kein Sammelbegriff in der Oberfläche**: Der Umschalter zeigt nur Namen mit Symbol. In Hilfe und Doku heißen sie
  „Bereiche“.
- **Eigene Person und vertretene Personen sind ein Bereich** (Familie), nicht je Person ein Bereich: Eltern haben oft
  mehrere Kinder und selbst kein Amt.
- **Vereinsleiter/-administratoren** bekommen eine Abteilung nur dann als eigenen Bereich, wenn sie dort selbst ein Amt
  haben (Variante c); alle übrigen Abteilungen bearbeiten sie im Bereich „Verein“ mit Filter nach Abteilung.
- Aufgaben auf der Startseite: nur, was jemand tun muss (siehe 5.5).

## 3. Ansätze

| Ansatz | Bewertung |
|---|---|
| **A: Orte entlang der Datenstruktur (Ich/Familie, Abteilung, Verein), jeder mit eigener Gliederung; Aufgabenliste aus B auf der Startseite** | **Gewählt.** Die Vermischung kann strukturell nicht entstehen; Personen ohne Amt sehen nur ihren Ort. |
| B: Aufgaben zuerst, flache Navigation mit Etiketten | Schnell für Vielbeschäftigte, aber Listen (Personen, Veranstaltungen) bleiben gemischt. |
| C: Rollen-Modus wie Profilwechsel | Klar, aber Rollen überschneiden sich (Leiter sind oft Übungsleiter), ständiges Umschalten; persönliche Dinge passen in keinen Hut. |

Varianten für Vereinsleiter: (a) jede Abteilung als eigener Bereich – lange Liste; (b) nur „Verein“ mit Filter –
Abteilungsleiter in Personalunion verlieren ihren Ort; **(c) gewählt** – eigener Abteilungsbereich nur bei Amt dort.

## 4. Begriffe

In der Oberfläche: „Ich“ (persönlicher Bereich mit Familie), Namen der Abteilungen, „Verein“, „Übersicht“, „Zu tun“.
In Hilfe und Doku: „Bereich“, „Bereich wechseln“. Alle übrigen Begriffe aus CLAUDE.md bleiben.

## 5. Regeln

### 5.1 Welche Bereiche jemand hat

| Bereich | Wer | Symbol |
|---|---|---|
| **Ich** | jeder Benutzer mit eigener Person oder mindestens einer vertretenen Person | Person |
| **<Abteilung>** | Abteilungsleiter oder Abteilungsadministrator dieser Abteilung (aktive Abteilung) | Piktogramm bzw. Symbol der Abteilung |
| **Verein** | Vereinsleiter oder Vereinsadministrator | Gebäude |

- Übungsleiter, Mitglieder, Eltern und Gäste haben **keinen** Abteilungs- oder Vereinsbereich.
- Hat jemand nur „Ich“, gibt es **keinen Umschalter** und kein Wort „Ich“: Das Menü ist einfach das persönliche Menü.
- Reihenfolge im Umschalter: Ich, Abteilungen in der Sortierung des Vereins, Verein.

### 5.2 Rahmen und Umschalter

- **Desktop:** Umschalter oben in der Seitenleiste (Name des aktuellen Bereichs mit Symbol, Klick öffnet die Liste),
  darunter nur die Punkte dieses Bereichs. Fußbereich wie heute (Benutzer, Hilfe, Dunkles Design).
- **Handy:** Umschalter im Kopf der Seite (aktueller Bereich als Knopf), Menü als Schublade mit denselben Punkten;
  die Hauptaktion der Seite bleibt unten in der `.action-bar`.
- **Seitenkopf:** Jede Seite außerhalb von „Ich“ zeigt den Bereich vor dem Titel („Turnen · Abrechnungen“). Die
  Veranstalter-Wechsler in Seitenköpfen entfallen.
- **Adresse:** Der Bereich steht in der URL (`/turnen/…` über die Abteilungs-ID oder einen Kurznamen, `/verein/…`);
  Seiten von „Ich“ ohne Präfix. Damit sind Links, Lesezeichen und Mails eindeutig. *(Festlegung des Builders: genaue
  Form der Adressen.)*
- Kein gemerkter Bereich *(Festlegung des Builders)*: Nach der Anmeldung und ohne Herkunft landet man immer auf der
  Startseite („Ich“); jeder Link trägt seinen Bereich in der Adresse.
- **Rechte** bleiben serverseitig wie heute; ein Bereich in der URL, auf den jemand kein Recht hat, ergibt 404.
- Ein Vereinsleiter/-administrator ohne Amt in einer Abteilung, der eine Adresse dieser Abteilung aufruft (z. B. aus
  einer Mail), wird auf dieselbe Seite im Verein mit Filter auf die Abteilung weitergeleitet *(Festlegung des
  Builders)*.

### 5.3 Ich (persönlicher Bereich mit Familie)

Punkte: **Übersicht** (= Startseite), **Termine**, **Tagesplan**, **Abrechnung**, **Nachweise**, **Daten**,
**Zugang**. Tagesplan, Abrechnung und Nachweise erscheinen unter denselben Bedingungen wie heute *(Festlegung des
Builders; keine neuen Rechte)*: Tagesplan, wenn die eigene Person Übungsleiter ist; Abrechnung, wenn jemand aus der
Familie abrechnet oder abgerechnet hat; Nachweise, wenn von jemandem aus der Familie etwas verlangt wird (auch von
Mitgliedern, nicht nur Übungsleitern).

- **Familie in einer Ansicht:** Listen zeigen alle Personen der Familie gemeinsam – die eigene Person und die
  vertretenen Personen genau so, wie die Seiten sie heute zeigen (`events.visibility.own_persons` usw.; Rechte und
  Volljährigkeitsregeln bleiben unverändert) *(Festlegung des Builders)*; jede Zeile nennt die Person. Darüber eine Leiste „Alle · <Name> · <Name>“
  zum Eingrenzen – nur, wenn jemand vertreten wird.
- Ohne eigene Mitgliedschaft (Eltern ohne Mitgliedschaft) erscheint die eigene Person in der Leiste nicht.
- Knöpfe und Meldungen nennen die Person: „Mia anmelden“, „Mia ist angemeldet.“
- **Daten:** eine Seite mit Reitern je Person (Kontakt, Abteilungsfelder, Einwilligungen, Auskunft); **Zugang** gilt
  nur für den eigenen Benutzer.
- Tagesplan, Abrechnung und Nachweise bleiben persönlich, auch für Übungsleiter mehrerer Abteilungen.
- **Termine** behält die Ansichten „Alle“ (Angebote zum Anmelden finden) und „Favoriten“ sowie den Filter nach
  Veranstalter; das ist ein Filter, kein Bereichswechsel *(Festlegung des Builders)*.

### 5.4 Abteilung und Verein

**Abteilung** (z. B. „Turnen“): **Übersicht**, **Personen**, **Veranstaltungen** (mit Terminen, Ferien und
Feiertagen, Arten und Funktionen), **Abrechnungen** (prüfen, freigeben, Stundensätze), **Nachweise** (prüfen,
Übersicht, Vorlagen), **Einstellungen** (Erscheinungsbild, Felder).

**Verein:** **Übersicht**, **Personen** (alle; Mitgliedschaften, CSV-Import, Person löschen, Auskunft),
**Veranstaltungen**, **Abrechnungen**, **Nachweise**, **Abteilungen** (anlegen, sortieren), **Einstellungen**
(Allgemein, Erscheinungsbild, E-Mail-Versand, Schlüssel, Piktogramme), **Technik** (nur Vereinsadministrator).

- Im Verein enthalten Personen, Veranstaltungen, Abrechnungen und Nachweise **den Verein und alle Abteilungen**;
  Filter „Abteilung“ (Standard: alle), jede Zeile mit Etikett „Verein“ bzw. Abteilung.
- **Neu anlegen** im Verein gilt für den Verein; für eine Abteilung wird sie im Formular ausdrücklich gewählt.
- Punkte erscheinen nur mit Recht (Administratoren geben nie frei, Leiter ändern kein Erscheinungsbild …); ein
  Bereich ohne sichtbare Punkte erscheint nicht.
- Wer Vereinsleiter und Abteilungsleiter ist, erreicht dieselben Seiten über beide Bereiche; das ist gewollt. Im
  Abteilungsbereich stehen dabei nur Abteilungsaktionen; Vereinsaktionen (Mitgliedschaften, Person löschen, Auskunft,
  Rumpfdaten) nur im Verein *(Festlegung des Builders)*.
- **Übersicht** einer Abteilung bzw. des Vereins: Aufgaben dieses Bereichs (wie 5.5, gefiltert), Kennzahlen
  (z. B. Termine dieser Woche, vorgemerkte Löschungen), Schnellzugriffe.

### 5.5 Startseite und „Zu tun“

- Die Startseite ist die Übersicht von „Ich“: oben **Zu tun** aus allen Bereichen, darunter die nächsten Termine der
  Familie.
- Jede Aufgabe: Text, Etikett (Person der Familie, Abteilung oder „Verein“), Link direkt in den Bereich und die Seite.
- **Was als Aufgabe zählt** (nur, was jemand tun muss): Stunden bestätigen; Abrechnung einreichen (Frist);
  Erklärung fehlt, Nachweis fehlt oder läuft ab; Einwilligung zu entscheiden (neu oder Inhalt geändert); Abrechnungen
  freigeben; Nachweise prüfen; vorgemerkte Löschungen mit Sperre oder nicht zugestellter Nachricht.
- Keine Aufgaben: Neuigkeiten und Änderungen (bleiben Push-Benachrichtigung bzw. am Termin).
- Leere Liste: „Nichts zu tun.“

### 5.6 Termine und Veranstaltungen über Bereiche hinweg

- Die **Terminseite** (Teilnahme, Teilnehmerliste, Stunden) bleibt eine Seite; sie öffnet sich in dem Bereich, aus dem
  man kommt (Ich, Abteilung, Verein). Aktionen auf ihr folgen wie heute den Rechten am Termin.
- Eine Veranstaltung gehört immer genau einem Veranstalter; im falschen Bereich aufgerufen leitet das Portal in den
  richtigen um (oder 404 ohne Recht). *(Festlegung des Builders.)*

## 6. Hilfe und Doku

- Hilfe neu gliedern nach Bereichen: „Erste Schritte“, „Ich und meine Familie“, „Für Übungsleiter“, „Für
  Abteilungen“, „Für den Verein“, „Datenschutz“; Kapitel und Screenshots an die neuen Seiten anpassen.
- ADR „Bereiche als Navigation“; `docs/ARCHITECTURE.md` (Rahmen, Navigation, URL-Schema).

## 7. Dem Builder überlassen

Technische Umsetzung des Bereichs in URLs und Views (Präfix, Middleware oder Parameter), wie bestehende Seiten in
die Bereiche umziehen (Weiterleitungen alter Adressen), Darstellung des Umschalters im Detail, Kennzahlen der
Übersichten, Aufteilung in Etappen und PRs.
