# 0019 – Schlüssel automatisch erzeugen, Geheimschlüssel exportieren und importieren

- Status: angenommen
- Datum: 2026-12-23

## Kontext

Bisher brauchte jedes Portal vorab erzeugte Schlüssel als Variablen: `PORTAL_SECRET_KEY` (Pflicht) und für
Push-Benachrichtigungen `PORTAL_VAPID_PUBLIC_KEY`/`…_PRIVATE_KEY`. Ein neues Portal soll ohne geheime Variablen
starten. Gleichzeitig muss eine alte Datenbank in einem neuen Container weiter funktionieren: Das SMTP-Passwort ist mit
dem Geheimschlüssel verschlüsselt, Links in Mails sind damit signiert. Fachlicher Entwurf:
[Schlüssel automatisch](../superpowers/specs/2026-12-23-schluessel-automatisch-design.md).

## Entscheidung

**Geheimschlüssel als Datei**

- `PORTAL_SECRET_KEY` gesetzt ⇒ gilt. Sonst liest das Portal `PORTAL_DATA_DIR/secret_key`; fehlt die Datei, erzeugt
  es beim Start einen zufälligen Schlüssel (`secrets`, mindestens 50 Zeichen). Mit `PORTAL_DEBUG=true` ohne Variable
  bleibt der feste Entwicklungsschlüssel. Die Herkunft steht in `settings.SECRET_KEY_SOURCE` (`env`, `file`, `debug`).
- Die Datei entsteht vollständig in einer temporären Datei mit Rechten 600 und wird per hartem Link sichtbar: atomar,
  gleichzeitige Starts erzeugen genau einen Schlüssel, und die Datei ist nie leer. Ohne harte Links gilt `O_EXCL`; ein
  Fehler beim Schreiben entfernt die Datei wieder.
- Ist das Verzeichnis nicht beschreibbar oder die Datei ungültig, bricht der Start mit klarer Meldung ab. Eine
  ungültige Datei wird nie überschrieben. Kein Schlüssel erscheint in Log, Protokoll, Seite oder Fehlermeldung.
- `portal/core/secret_key.py` importiert nichts aus Django, weil `settings.py` es vor dem Laden der Apps nutzt.

**VAPID-Schlüssel in der Datenbank**

- Beide Variablen gesetzt ⇒ gelten. Sonst erzeugt `notifications.services.vapid_keys` einmalig ein Paar und speichert
  es als Einzelzeile in der Datenbank. Push-Benachrichtigungen sind damit ohne Einrichtung verfügbar. Das Paar wandert
  mit der Datenbank; es gibt keinen Export.

**Seite „Verein“ → „Schlüssel“**

- `verein/schluessel/`, nur für Vereinsadministratoren und nur nach erneuter Anmeldung (allauth). Benutzer ohne Recht
  bekommen 403, bevor nach dem Passwort gefragt wird.
- Die Seite zeigt nur die Herkunft. **Exportieren** ist ein POST (kein Abruf per Link oder Vorabruf) und liefert
  `secret-key-JJJJ-MM-TT.txt` mit `Cache-Control: no-store`. **Importieren** nimmt eine Datei oder eingefügten Text,
  prüft ihn (`secret_key.validate`: 50–200 druckbare Zeichen ohne Leerraum, Zeilenumbruch am Ende wird entfernt) und
  ersetzt die Datei atomar; die bisherige bleibt als `secret_key.bak`.
- **Neustart nach dem Import:** Gunicorn läuft mit einem Worker ohne `preload_app`. `gunicorn.conf.py` setzt im Worker
  die PID des Hauptprozesses (`PORTAL_GUNICORN_MASTER_PID`, intern); `portal/core/restart.py` schickt ihr nach dem
  Commit und etwa einer Sekunde (die Antwort geht noch raus) ein `SIGHUP`. Gunicorn startet den Worker sauber neu, der
  neue lädt die Einstellungen und damit den Schlüssel. Signalisiert wird nur, wenn die PID der eigene Elternprozess
  ist, nie unter `runserver`, pytest oder `manage.py`; dort fordert die Seite zum Neustart von Hand auf. Der Neustart
  steht im Änderungsprotokoll („Neustart nach Import des Geheimschlüssels angefordert“). Ist der importierte
  Schlüssel derselbe, der schon gilt, startet nichts neu („Dieser Schlüssel gilt bereits.“). Gunicorn darf PID 1 sein
  (`exec` im `docker-entrypoint.sh`).
- Bis der neue Schlüssel geladen ist, weist die Seite darauf hin und der Export ist gesperrt (403), damit niemand
  versehentlich den noch geladenen alten Schlüssel als neuen aufbewahrt; das bleibt als Sicherung, falls der Neustart
  ausbleibt.
- Kommt der Schlüssel aus der Variable oder dem Entwicklungsmodus, sind Export und Import gesperrt (403).
- Export und Import stehen im Änderungsprotokoll (Bereich „Verein und Abteilungen“), ohne den Schlüssel.
- Läuft die erneute Anmeldung während eines POST ab, leitet das Portal zur erneuten Anmeldung und danach zurück auf
  die Seite. Anders als allauths eigener Decorator merkt es sich die POST-Daten nicht in der Sitzung, weil sie den
  Schlüssel enthalten können (`accounts.permissions.reauthenticated_required`).

## Folgen

- Ein Stack braucht keine geheimen Variablen mehr; bestehende Installationen mit Variablen laufen unverändert weiter.
- Das Volume-Backup enthält Schlüssel und verschlüsseltes SMTP-Passwort beisammen und muss entsprechend geschützt
  werden. Die Datenbank-Backups enthalten den Schlüssel nicht; zum Wiederherstellen auf einem neuen Server gehört der
  Export dazu.
- Die Variablen bleiben für Schlüssel außerhalb des Volumes (Secret der Container-Plattform), mehrere Container mit
  eigenen Volumes und Tests.
- Ein Import startet das Portal neu (unter Gunicorn von selbst) und meldet alle ab. Die Meldung nach dem Import kann
  dabei verloren gehen, weil Sitzung und Nachrichten am alten Schlüssel hängen.

## Verworfen

- **Geheimschlüssel in der Datenbank:** Django braucht ihn vor der Datenbank, und jede Kopie der Datenbank hätte
  Schlüssel und verschlüsseltes Passwort beisammen.
- **Variable abschaffen:** Bräche CI, Tests und den Fall „Schlüssel bewusst außerhalb des Volumes“.
- **Schlüsselrotation, mehrere Schlüssel gleichzeitig, Export der VAPID-Schlüssel:** nicht nötig (Nicht-Ziele der Spec).
