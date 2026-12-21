# Betrieb

Das Portal läuft als **ein Docker-Container** (`ghcr.io/tlandsberger/sport-club-portal`) mit einem Volume für `/data`.
Eine Installation bedient genau einen Verein.

**Stand:** Es gibt noch keinen Produktions-Stack. Er kommt später als eigener Schritt, den der Maintainer freigibt; bis
dahin läuft das Portal nur lokal und in der CI. Zum Stack gehören: die Umgebungsvariablen unten, das Volume `/data`,
die Anbindung an einen Reverse-Proxy, der Healthcheck `GET /healthz` und das Backup des Volumes nach dem App-Backup
um 02:00. Eine Testinstanz mit Image `:main` läuft als eigener Dienst.

## Umgebungsvariablen

Alle Variablen stehen in `portal/settings.py`. Vereinsinhalte (Name, Logo, Farben, Texte, Kontakt) gehören nicht hierher,
sie stellt der Vereinsadministrator im Portal unter „Verein“ ein.

| Variable | Pflicht | Beispiel / Standard | Bedeutung |
|---|---|---|---|
| `PORTAL_SECRET_KEY` | ja | `openssl rand -base64 48` | Geheimschlüssel (Sitzungen, Tokens). Ohne ihn startet das Portal nur mit `PORTAL_DEBUG=true` |
| `PORTAL_BASE_URL` | ja | `https://portal.example.org` | Öffentliche Adresse (Links in Mails, CSRF). Standard `http://localhost:8000` |
| `PORTAL_ALLOWED_HOSTS` | ja | `portal.example.org` | erlaubte Hostnamen, kommagetrennt; `localhost` und `127.0.0.1` sind immer erlaubt (Healthcheck) |
| `PORTAL_INITIAL_ADMIN_EMAIL` | beim ersten Start | `du@example.org` | lädt diese Adresse als ersten Vereinsadministrator ein, solange keiner seinen Zugang eingerichtet hat |
| `PORTAL_EMAIL_HOST` | ja | `smtp.example.org` | SMTP-Server |
| `PORTAL_EMAIL_PORT` | – | `587` | SMTP-Port |
| `PORTAL_EMAIL_USER` / `PORTAL_EMAIL_PASSWORD` | ja | Postfach-Zugang | |
| `PORTAL_EMAIL_USE_TLS` | – | `true` | STARTTLS |
| `PORTAL_EMAIL_FROM` | ja | `Vereinsportal <portal@example.org>` | Absenderadresse; den Absendernamen legt der Verein im Portal fest, sonst gilt der Name hier |
| `PORTAL_EMAIL_FILE_PATH` | – | `/data/mails` | ohne `PORTAL_EMAIL_HOST`: Mails als Dateien (Tests, E2E) statt auf die Konsole |
| `PORTAL_VAPID_PUBLIC_KEY` / `PORTAL_VAPID_PRIVATE_KEY` | – | `manage.py generate_vapid_keys` | Schlüssel für Push-Benachrichtigungen; ohne sie geht alles per Mail |
| `PORTAL_VAPID_SUBJECT` | – | `mailto:portal@example.org` | Kontakt für Push-Dienste; Standard `mailto:portal@localhost` |
| `PORTAL_DATA_DIR` | – | `/data` | Datenbank (`portal.sqlite3`), Backups (`backups/`), hochgeladene Bilder (`uploads/`) und CSV-Dateien eines laufenden Imports (`imports/`, nach dem Import bzw. spätestens nach einem Tag gelöscht) |
| `PORTAL_BACKUP_HOUR` / `PORTAL_BACKUP_KEEP_DAYS` | – | `2` / `14` | nächtliches Backup: Uhrzeit (volle Stunde) und Aufbewahrung in Tagen |
| `PORTAL_SECURE_COOKIES` | – | `true` (ohne `PORTAL_DEBUG`) | nur für lokale Tests ohne HTTPS auf `false`; schaltet auch HSTS ein bzw. aus |
| `PORTAL_TRUSTED_PROXIES` | – | private Netze | Reverse-Proxys, deren `X-Forwarded-For` als echte Client-IP gilt |
| `PORTAL_WEBAUTHN_ALLOW_INSECURE_ORIGIN` | – | `false` | erlaubt Passkeys ohne HTTPS; nur für Tests (mit `PORTAL_DEBUG` automatisch an) |
| `PORTAL_DEBUG` | – | `false` | nur Entwicklung |
| `PORTAL_VERSION` | – | aus dem Image | setzt der Release-Workflow beim Bauen; steht in der Fußzeile (Link auf die Release-Notes) |

Ohne `PORTAL_EMAIL_HOST` gehen Mails auf die Konsole (Container-Log), mit `PORTAL_EMAIL_FILE_PATH` in Dateien.

## Erster Start

1. Container mit den Variablen oben starten (später als Stack auf der Container-Plattform).
2. Der Container sichert vor offenen Migrationen die Datenbank, migriert und führt `manage.py bootstrap_admin` aus. Das
   lädt `PORTAL_INITIAL_ADMIN_EMAIL` als Vereinsadministrator ein, solange es keinen mit eingerichtetem Zugang gibt. Der
   Link steht zusätzlich im Container-Log, falls die Mail nicht ankommt.
3. Link öffnen → „Einladung annehmen“ → Passkey und/oder Passwort einrichten.
4. Unter „Verein“ Name, Kontakt und Erscheinungsbild einstellen und die Abteilungen anlegen. Danach unter „Personen“
   Personen anlegen oder per CSV importieren und einladen. Eine Abteilung genügt: Dann blendet das Portal alles
   Abteilungsbezogene aus.

Die Demodaten des fiktiven „TSV Musterstadt“ (`manage.py seed_demo`) sind nur für Entwicklung, Vorführung und die
E2E-Tests. Der Befehl läuft nur mit `PORTAL_DEBUG=true` oder `--force` und nur in ein leeres Portal. In Produktion nie
ausführen.

### Einladungen und Mail-Scanner

Mailfilter (z. B. Microsoft Safe Links) öffnen Links in einer Sandbox und klicken dort sogar Buttons. Deshalb gibt
„Einladung annehmen“ nur eine **Einrichtungs-Sitzung** (30 Minuten): Erst mit einem eingerichteten Passkey oder
Passwort gibt es Zugang, und nur für die Sitzung, die ihn eingerichtet hat. Bis dahin bleibt der Link 7 Tage gültig
und kann beliebig oft geöffnet werden. Wer keinen Passkey und kein Passwort will, wählt „Lieber per Code anmelden“.

- **Link ohne Mail:** auf der Seite der Person im Abschnitt „Zugang“ unter „Nur Einladungslink“ bzw. „Neuer Einladungslink“
  (erzeugt jeweils einen neuen Link).
- **Rettungsweg** ohne Oberfläche (z. B. wenn keine Mail ankommt):
  ```bash
  docker exec portal python manage.py invite du@example.org --admin --no-mail   # Link wird ausgegeben
  ```
- Der erste Vereinsadministrator wird beim Neustart erneut eingeladen, solange er seinen Zugang nicht eingerichtet hat und
  die alte Einladung abgelaufen ist.

## Backup und Wiederherstellung

- Täglich um 02:00 schreibt die App `portal-JJJJ-MM-TT.sqlite3` nach `/data/backups/` (14 Tage). Sofort-Backup:
  `docker exec portal python manage.py backup_db`. Geplant: Mit dem Produktions-Stack sichert ein Volume-Backup
  das ganze Volume um 02:30; bis dahin gibt es keine Sicherung außerhalb des Volumes.
- Die Backups enthalten nur die Datenbank. Logos, App-Icon und Piktogramme liegen unter `/data/uploads/`; sie sichert nur
  das Backup des ganzen Volumes. Die Datenbank sichert auch die Texte und Farben des Vereins.
- Vor Migrationen: Startet ein neues Image mit offenen Datenbank-Migrationen, schreibt der Container vorher
  `portal-vor-migration-<Zeitpunkt>-<Version>.sqlite3` nach `/data/backups/`. Ohne offene Migrationen
  (normaler Neustart) entsteht keins. Sobald danach ein reguläres Backup geschrieben ist (nachts oder per
  `backup_db`), lief die neue Version und das Vor-Migration-Backup wird gelöscht. Schlägt eine Migration fehl, startet
  der Container nicht; zurück geht es dann mit dem alten Image und diesem Backup (Wiederherstellen wie unten).
- Wiederherstellen:
  ```bash
  docker stop portal
  # im Volume: Backup an die Stelle der Datenbank kopieren und WAL-Dateien entfernen
  cp backups/portal-2026-12-14.sqlite3 portal.sqlite3 && rm -f portal.sqlite3-wal portal.sqlite3-shm
  docker start portal
  ```

## Updates und Releases

- Jeden Sonntag 23:00 entsteht automatisch ein Release, wenn es neue Commits gibt (Version, Changelog, Image).
  Manuell: GitHub → Actions → „Release“ → „Run workflow“. Ist die CI für den Commit auf `main` schon grün, übernimmt
  das Release das Ergebnis; sonst läuft sie im Release noch einmal.
- Geplant, sobald der Produktions-Stack steht: Renovate hebt dort nach einem Release die feste
  Version an; Patch und Minor werden automatisch gemergt, Major nur nach Freigabe, die Container-Plattform deployt. Bis dahin endet
  der Ablauf beim Image in der Registry.
- Datenbank-Migrationen laufen beim Start des Containers, vorher mit Backup (siehe oben).
- Testinstanz: Nach jeder grünen CI auf `main` pusht der Workflow „Image für die Testinstanz“ das Image `:main`
  (Version `main-<Commit>`). Eine Testinstanz (eigener Dienst, noch nicht angelegt) betreibt damit
  `https://portal-test.example.org` mit eigenen, leeren Daten. So lässt sich Gemergtes vor dem Sonntags-Release ausprobieren.
- Zurückrollen (mit dem künftigen Stack): Image-Tag im Stack auf die Vorversion setzen. Bei neuen Migrationen vorher aus dem Backup
  wiederherstellen.

## Client-IP hinter dem Reverse-Proxy

Das Portal ersetzt die Verbindungsadresse des Reverse-Proxys durch die echte Quell-IP aus `X-Forwarded-For`: von rechts der
erste Eintrag, der kein vertrauenswürdiger Proxy ist (`PORTAL_TRUSTED_PROXIES`). Andere Header, etwa
`CF-Connecting-IP`, wertet es nicht aus. Die IP erscheint unter „Meine Anmeldung → Angemeldete Geräte“ und zählt für
die Sperre gegen Durchprobieren.

Der Proxy muss den Header vertrauenswürdig setzen. Er übernimmt ein vorgelagertes `X-Forwarded-For` nur aus
vertrauenswürdigen Netzen und setzt es sonst selbst.

## Push-Benachrichtigungen (VAPID)

Push-Benachrichtigungen brauchen ein Schlüsselpaar. Einmal erzeugen und als `PORTAL_VAPID_PUBLIC_KEY` und
`PORTAL_VAPID_PRIVATE_KEY` setzen:

```bash
docker exec portal python manage.py generate_vapid_keys
```

Den privaten Schlüssel nie ins Repo legen. Wechselt das Paar, funktionieren die bisherigen Abos nicht mehr; die Benutzer
schalten sie unter „Meine Anmeldung“ neu ein. Ohne Schlüssel kommt alles per Mail.

## Mail

Das Portal versendet Einladungen, Anmeldecodes, Hinweise zur Sicherheit des Zugangs, Bestätigungen für E-Mail-Adressen
und Benachrichtigungen. Der Absendername und die Fußzeile stehen im Portal unter „Verein“ → „Allgemein“; die
Absenderadresse kommt aus `PORTAL_EMAIL_FROM` und muss beim Mail-Anbieter erlaubt sein.

## Überwachung

- `GET /healthz` (Docker-Healthcheck im Image).

## Einmalige Einstellungen auf GitHub

1. **Default-Branch** auf `main` stellen (Settings → General). Entwicklung über Pull Requests nach `main`.
2. **Renovate-App** für das Repo freischalten (Renovate-Konfiguration liegt im Repo).
3. Nach dem ersten Release das Paket `sport-club-portal` unter Packages auf **public** stellen.
