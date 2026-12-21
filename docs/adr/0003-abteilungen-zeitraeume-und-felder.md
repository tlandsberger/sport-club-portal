# 0003 – Abteilungen, Zeiträume und eigene Felder

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Der Verein hat eine oder mehrere Abteilungen. Jede Abteilung erfasst andere Angaben zu ihren Mitgliedern, und
Mitglieder treten aus und wieder ein. Eigene Tabellen je Abteilung würden für jede neue Abteilung Code und Migrationen
verlangen. Ein Einspartenverein soll sich nicht durch Abteilungsauswahlen klicken müssen, die für ihn sinnlos sind.

## Entscheidung

### Abteilungen

- **`club.Department`** mit Name, Kurzname, Reihenfolge und Status „aktiv“. Abteilungen werden nicht gelöscht, nur
  deaktiviert: Inaktive Abteilungen erscheinen nirgends zur Auswahl, ihre Daten bleiben. Anlegen, Umbenennen und
  Sortieren darf der Verein (Vereinsleiter und Vereinsadministrator).
- **Einspartenverein ohne Schalter.** Gibt es genau eine aktive Abteilung, blendet die Oberfläche Abteilungsauswahl,
  -spalten und -filter aus und legt neue Abteilungsmitgliedschaften ohne Auswahl in dieser Abteilung an. Mit der zweiten
  Abteilung erscheint alles. Es gibt bewusst keinen Schalter „Ein-/Mehrsparten“.
- **CSV-Import im Einspartenverein:** Ohne Spalte „Abteilungen“ treten neue Personen automatisch der einen Abteilung bei,
  ebenso Zeilen mit Vereinsdaten (Mitgliedsnummer oder Eintritt) und Zeilen mit Feldwerten für Vereinsmitglieder. Eine
  vorhandene Person ohne Vereinsmitgliedschaft und ohne Vereinsdaten in der Zeile bleibt, was sie ist. Der Beitritt gilt
  also nur für neue Vereinsmitglieder, nicht für bestehende Nichtmitglieder.

### Zeiträume

- **Eine Zeile je Abteilung und Zeitraum** (`DepartmentMembership`: Eintritt, optional Austritt). Aktiv ist, wer heute
  einen offenen Zeitraum hat oder dessen Austritt nicht in der Vergangenheit liegt.
- **Ein Wiedereintritt legt einen neuen Zeitraum an**, die alten bleiben als Historie. Zeiträume derselben Person in
  derselben Abteilung dürfen sich nicht überschneiden.
- **Fehler sind Meldungen, keine 500.** Ein Eintritt, der sich überschneidet oder vor dem Vereinseintritt liegt, ein
  Austritt vor dem Eintritt oder nach dem Vereinsaustritt: Das Portal lehnt es im Formular mit einer verständlichen
  Meldung ab (Service-Ausnahme `MembershipError`).
- **Austritt aus dem Verein** beendet offene Zeiträume zum selben Datum ([0002](0002-personen-und-rollen.md)).

### Eigene Felder

- **Felder legen die Abteilungsadministratoren im Portal fest** (`FieldDefinition`): Bezeichnung, Art (Text, Zahl mit
  Einheit, Datum, Ja/Nein, Auswahl, Mehrfachauswahl), Pflichtfeld, „Selbst änderbar“, Reihenfolge, aktiv.
  Auswahlwerte (`FieldOption`) sind geordnet und lassen sich umbenennen und löschen. Es werden keine Vorlagen
  mitgeliefert.
- **Werte als JSON je Person und Abteilung** (`DepartmentProfile.values`), nicht je Zeitraum: Sie bleiben bei einem
  Wiedereintritt erhalten. Der Schlüssel eines Feldes entsteht einmal aus der Bezeichnung und ändert sich nicht mehr.
  Auswahlwerte werden als Verweis auf `FieldOption` gespeichert.
- **Wer pflegt:** Abteilungsleiter und -administratoren und der Verein immer; die Person selbst und ihre Vertreter unter
  „Meine Daten“ nur bei Feldern mit „Selbst änderbar“.
- **Feld oder Auswahlwert ändern, nachdem Werte existieren:** Gespeicherte Werte bleiben erhalten. Ein gelöschter
  Auswahlwert erscheint als „(gelöschter Wert)“; das Speichern anderer Felder klappt weiter.
- **Pflichtfelder:** `fields.set_values` erzwingt sie nur für die übergebenen Schlüssel, weil der CSV-Import Teil-Updates
  braucht. Die Vollständigkeit erzwingen die Formulare (`form_for`). Direkte Service-Aufrufe können Pflichtfelder leer
  lassen.
- **Interessen und Ähnliches** sind keine festen Konzepte mehr, sondern Felder der Art Mehrfachauswahl.

## Konsequenzen

- ➕ Eine neue Abteilung braucht keinen Code und keine Migration.
- ➕ Der Einspartenverein sieht nichts von Abteilungen, der Mehrspartenverein ohne Umstellung alles.
- ➕ Die Historie der Abteilungszeiträume bleibt erhalten, die Feldwerte überleben den Wiedereintritt.
- ➖ JSON-Werte lassen sich in SQLite schlechter filtern als Spalten. Für Zielgruppen (Etappe 2) muss ein Filter je Feldart
  eine Abfrage bauen; bei der Größe eines Vereins ist das unkritisch.
- ➖ Pflichtfelder sind nur an der Oberfläche garantiert, nicht in jedem Service-Aufruf.
- ➖ Wird eine zweite Abteilung angelegt, ändert sich die Oberfläche für alle sichtbar.

## Verworfene Alternativen

- **Eigene Tabellen je Abteilung:** jede neue Abteilung bräuchte Code und Migrationen.
- **Wert-Tabelle (eine Zeile je Person und Feld):** Filtern wäre leichter, aber Lesen, Speichern und Auditieren je Person
  und Abteilung brauchen mehr Abfragen und Code; die JSON-Variante hält die Werte einer Person beisammen.
- **Werte je Zeitraum:** Beim Wiedereintritt gingen sie verloren oder müssten kopiert werden.
- **Schalter „Einspartenverein“:** Er könnte der Anzahl der Abteilungen widersprechen. Die Anzahl der aktiven
  Abteilungen entscheidet selbst.
- **Mitgelieferte Feldvorlagen je Sportart:** Der Code bliebe nicht vereinsneutral.
