# Schlüssel automatisch erzeugen, Geheimschlüssel exportieren und importieren

- Stand: 2026-12-23 (kurzer Entwurf, vom Maintainer im Gespräch freigegeben)

## Zweck

Ein neues Portal soll ohne vorab erzeugte Schlüssel starten: Der Stack braucht dann keine geheimen Variablen. Damit
eine alte Datenbank in einem neuen Container weiter funktioniert (gespeichertes SMTP-Passwort, alte Links), lässt
sich der Geheimschlüssel über die Oberfläche exportieren und importieren.

**Nicht-Ziele:** Schlüsselrotation, mehrere Schlüssel gleichzeitig, Export der VAPID-Schlüssel (sie stehen in der
Datenbank und wandern mit ihr).

## Ansätze

| Ansatz | Bewertung |
|---|---|
| **Geheimschlüssel als Datei `/data/secret_key`, VAPID in der Datenbank, Variablen haben Vorrang** | **Gewählt.** Django braucht den Schlüssel vor der Datenbank; ein Datenbank-Backup allein enthält ihn nicht (SMTP-Passwort bleibt dort geschützt). |
| Geheimschlüssel in der Datenbank | Umständlich (Einstellungen vor der Datenbank), und jede Kopie der Datenbank hätte Schlüssel und verschlüsseltes Passwort beisammen. |
| Variable abschaffen | Bräche CI, Tests und den Fall „Schlüssel bewusst außerhalb des Volumes“ (Docker Secret). |

## Regeln

- **Geheimschlüssel:** `PORTAL_SECRET_KEY` gesetzt ⇒ gilt. Sonst liest das Portal `PORTAL_DATA_DIR/secret_key`; fehlt
  die Datei, erzeugt es beim Start einen zufälligen Schlüssel (mindestens 50 Zeichen, `secrets`) und legt ihn atomar
  mit Rechten 600 an (gleichzeitige Starts erzeugen genau einen). Mit `PORTAL_DEBUG=true` ohne Variable bleibt der
  feste Entwicklungsschlüssel. Ist das Verzeichnis nicht beschreibbar, bricht der Start mit klarer Meldung ab.
- **VAPID:** `PORTAL_VAPID_PUBLIC_KEY`/`…_PRIVATE_KEY` gesetzt ⇒ gelten. Sonst erzeugt das Portal einmalig ein Paar und
  speichert es in der Datenbank; Push-Benachrichtigungen sind damit ohne Einrichtung verfügbar.
- **Seite „Verein“ → „Schlüssel“** (`verein/schluessel/`): nur Vereinsadministratoren, nur nach erneuter Anmeldung
  (allauth „Erneut anmelden“); sonst 403 bzw. Weiterleitung zur erneuten Anmeldung.
  - Zeigt, woher der Schlüssel kommt (Datei oder Variable), nie den Schlüssel selbst.
  - **Exportieren:** Download `secret-key-<JJJJ-MM-TT>.txt`, `Cache-Control: no-store`, Hinweis „Bewahre die Datei
    sicher und getrennt von den Backups auf.“
  - **Importieren:** Datei hochladen oder Text einfügen; Prüfung (50–200 druckbare Zeichen ohne Leerraum). Schreibt
    atomar nach `secret_key`, die bisherige Datei bleibt als `secret_key.bak`. Danach startet das Portal unter Gunicorn
    von selbst neu (`SIGHUP` an den Hauptprozess, protokolliert): „Der Schlüssel ist gespeichert. Das Portal startet
    neu, melde dich gleich wieder an.“ Ohne Gunicorn Hinweis: „Starte das Portal neu, damit der Schlüssel gilt. Alle
    werden dabei abgemeldet.“ Gilt der Schlüssel schon: „Dieser Schlüssel gilt bereits.“, kein Neustart.
  - Kommt der Schlüssel aus der Variable, sind Export und Import gesperrt (Hinweis).
  - Weicht die Datei nach einem Import vom geladenen Schlüssel ab, ist der Export bis zum Neustart gesperrt (Sicherung, falls der Neustart ausbleibt): „Starte
    das Portal zuerst neu, dann kannst du den neuen Schlüssel exportieren.“
  - Export und Import werden protokolliert, ohne den Schlüssel.
- Hilfe (Kapitel „Verein“), `docs/betrieb.md` (Variablen optional, Ablauf „alte Datenbank in neuem Container“),
  ADR 0019.
