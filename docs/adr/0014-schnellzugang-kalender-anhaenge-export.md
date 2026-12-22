# 0014 – Schnellzugang, Kalender-Abo, Anhänge und Excel-Export

- Status: angenommen
- Datum: 2026-12-22

## Kontext

Termine sollen über Aushänge erreichbar sein und im Kalender erscheinen. Veranstaltungen brauchen Dateien, die Leitung
Listen zum Weiterverarbeiten. Alle vier Wege führen Daten aus dem Portal heraus oder an der Anmeldung vorbei.

## Entscheidung

**Schnellzugang** (`quicklinks.py`)

- Code mit 6 Zeichen ohne verwechselbare Zeichen je Termin oder Veranstaltung, `/q/<code>/` mit Login-Pflicht,
  QR-Code (`segno`) als SVG oder PNG mit `PORTAL_BASE_URL`.
- Ein Code gibt **keine Rechte**: Weiter geht es nur, wenn der Benutzer das Ziel sieht. Unbekannt und nicht sichtbar
  sind nicht zu unterscheiden.

**Kalender-Abo** (`calendar.py`)

- Je Benutzer und eigener bzw. vertretener Person ein Feed mit eigenem Schlüssel, abrufbar ohne Anmeldung. Für
  volljährige Vertretene gibt es keinen.
- **Die Berechtigung wird bei jedem Abruf geprüft** (aktiver Benutzer, Person noch eigene oder vertretene). Ohne
  Berechtigung antwortet das Portal mit 404 und löscht das Abo, damit der alte Link nicht wieder auflebt.
  Anlegen, Erneuern und Löschen werden protokolliert, Abrufe nicht.
- Inhalt nur zu dieser Person: Teilnahmen der letzten 180 Tage und kommende, Favoriten ohne Teilnahme „unter Vorbehalt“.

**Anhänge** (`attachments.py`)

- PDF, JPG, PNG, DOCX, XLSX, ODT bis 10 MB, unter `MEDIA_ROOT/anhaenge/<Veranstaltung>/<Zufall>.<Endung>`, Dateiname
  bereinigt. Keine `MEDIA_URL`: Ausgeliefert wird nur über Views mit Rechteprüfung. Gäste sehen nur „Für Gäste
  sichtbar“.
- **Geprüft werden nur Endung und Größe**. Deshalb kommt der Content-Type aus der Endung, mit `nosniff`
  und eigener enger CSP. Bilder werden mit `sandbox` angezeigt, Office-Dateien heruntergeladen. PDF zeigt der Browser
  an, ohne `sandbox`, sonst blockiert er die Ansicht.

**Excel-Export** (`export.py`)

- Termin: wer die Teilnehmerliste sieht. Veranstaltung mit Zeitraum: Leitung und Administration (Blätter „Teilnahmen“
  und „Anwesenheit“). Spalten aus den Feldern des Veranstalters. Notfallkontakte nur beim Termin.
- Die Datei entsteht im Speicher und wird protokolliert.
- **Formelschutz:** Jede Textzelle ist ausdrücklich Text, damit Eingaben wie `=…` nie als Formel gelten.

## Konsequenzen

- ➕ Aushänge und Kalender funktionieren ohne neue Rechte.
- ➖ Wer den Kalender-Link kennt, sieht die Termine dieser Person, bis er erneuert wird.
- ➖ Der Inhalt von Anhängen wird nicht geprüft. Skripte in PDF begrenzt nur der PDF-Viewer des Browsers.
- ➖ Anhänge liegen nicht im Datenbank-Backup.
- ➖ Heruntergeladene Excel-Dateien liegen außerhalb der Kontrolle des Portals.

## Verworfene Alternativen

- **Code als Zugang ohne Anmeldung:** Ein Aushang würde Daten für alle öffnen.
- **Kalender-Abo mit Passwort:** Viele Kalender-Apps können das nicht zuverlässig.
- **Öffentliche Medien-URL:** keine Rechteprüfung.
- **CSV statt Excel:** nur ein Blatt, Formeln und Zeichensatz je nach Programm.
