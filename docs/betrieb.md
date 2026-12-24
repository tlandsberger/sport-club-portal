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
| `PORTAL_SECRET_KEY` | – | automatisch: Datei `/data/secret_key` | Geheimschlüssel (Sitzungen, Tokens, verschlüsseltes SMTP-Passwort, verschlüsselte Bankdaten). Ohne Variable erzeugt das Portal ihn beim ersten Start selbst, siehe „Geheimschlüssel“. Gesetzt hat die Variable Vorrang |
| `PORTAL_BASE_URL` | ja | `https://portal.example.org` | Öffentliche Adresse (Links in Mails, CSRF, Anmeldelink und Gast-Seite, Kalender-Abo, QR-Codes). Standard `http://localhost:8000` |
| `PORTAL_ALLOWED_HOSTS` | ja | `portal.example.org` | erlaubte Hostnamen, kommagetrennt; `localhost` und `127.0.0.1` sind immer erlaubt (Healthcheck) |
| `PORTAL_TEST_MAIL_DIR` | – | `/data/mails` | **nur für Tests und E2E:** Mails als Dateien in dieses Verzeichnis (muss für das Portal beschreibbar sein; Django legt es an, wenn der übergeordnete Ordner beschreibbar ist); die Mail-Einstellungen des Vereins gelten dann nicht. In Produktion nicht setzen |
| `PORTAL_VAPID_PUBLIC_KEY` / `PORTAL_VAPID_PRIVATE_KEY` | – | automatisch: in der Datenbank | Schlüssel für Push-Benachrichtigungen. Ohne Variablen erzeugt das Portal das Paar beim ersten Bedarf und speichert es in der Datenbank; gesetzt haben beide Vorrang (`manage.py generate_vapid_keys`) |
| `PORTAL_VAPID_SUBJECT` | – | `mailto:portal@example.org` | Kontakt für Push-Dienste; Standard `mailto:portal@localhost` |
| `PORTAL_DATA_DIR` | – | `/data` | Geheimschlüssel (`secret_key`, beim Import die bisherige Datei als `secret_key.bak`), Datenbank (`portal.sqlite3`), Backups (`backups/`), hochgeladene Bilder, Anhänge und Nachweise (`uploads/`) und CSV-Dateien eines laufenden Imports (`imports/`, nach dem Import bzw. spätestens nach einem Tag gelöscht) |
| `PORTAL_BACKUP_HOUR` / `PORTAL_BACKUP_KEEP_DAYS` | – | `2` / `14` | nächtliches Backup: Uhrzeit (volle Stunde) und Aufbewahrung in Tagen |
| `PORTAL_SECURE_COOKIES` | – | `true` (ohne `PORTAL_DEBUG`) | nur für lokale Tests ohne HTTPS auf `false`; schaltet auch HSTS ein bzw. aus |
| `PORTAL_TRUSTED_PROXIES` | – | private Netze | Reverse-Proxys, deren `X-Forwarded-For` als echte Client-IP gilt |
| `PORTAL_WEBAUTHN_ALLOW_INSECURE_ORIGIN` | – | `false` | erlaubt Passkeys ohne HTTPS; nur für Tests (mit `PORTAL_DEBUG` automatisch an) |
| `PORTAL_DEBUG` | – | `false` | nur Entwicklung |
| `PORTAL_VERSION` | – | aus dem Image | setzt der Release-Workflow beim Bauen; steht in der Fußzeile (Link auf die Release-Notes) |

Den Mail-Versand (SMTP) und den ersten Vereinsadministrator stellst du nicht über Variablen ein, sondern im Portal (siehe „Erster Start“ und „Mail“). Geheime Variablen braucht ein neues Portal nicht: Geheimschlüssel und Schlüssel für Push-Benachrichtigungen erzeugt es selbst ([ADR 0019](adr/0019-schluessel-automatisch.md)). Der Geheimschlüssel verschlüsselt außerdem das SMTP-Passwort in der Datenbank: Wechselt er, musst du das Passwort unter „Verein“ → „E-Mail-Versand“ neu eingeben, und die Bankdaten sind unlesbar (siehe „Bankdaten und Geheimschlüssel“).

## Erster Start

1. Container mit den Variablen oben starten (später als Stack auf der Container-Plattform). Geheime Variablen sind
   nicht nötig; den Geheimschlüssel legt das Portal unter `/data/secret_key` an.
2. Der Container sichert vor offenen Migrationen die Datenbank, migriert und führt `manage.py setup_code` aus. Solange
   es keinen Benutzer gibt, erzeugt das einen **Einrichtungscode** (`XXXX-XXXX-XXXX`) und schreibt ihn ins Container-Log.
   Jeder Neustart erzeugt einen neuen Code, der alte gilt dann nicht mehr.
3. Code aus dem Log holen (`docker logs portal`) und `PORTAL_BASE_URL` im Browser öffnen: Die Seite „Portal einrichten“
   fragt den Code ab. Danach gibst du Name und Kurzname des Vereins sowie Vorname, Nachname und E-Mail-Adresse
   der eigenen Person an. Du wirst Vereinsadministrator. Nach 5 Fehlversuchen ist die Eingabe 15 Minuten gesperrt; ein
   Neustart des Containers umgeht die Sperre (neuer Code).
4. Passkey und/oder Passwort einrichten. Ohne Mail-Versand geht die Anmeldung per Code noch nicht.
5. Unter „Verein“ → „E-Mail-Versand“ den SMTP-Server eintragen und mit „Testmail senden“ prüfen. Ohne Mail-Versand
   gehen keine Mails raus, auch keine Einladungen; Vereinsadministratoren sehen dazu einen Hinweis auf der Startseite.
6. Unter „Verein“ Kontakt und Erscheinungsbild einstellen und die Abteilungen anlegen. Danach unter „Personen“
   Personen anlegen oder per CSV importieren und einladen. Eine Abteilung genügt: Dann blendet das Portal alles
   Abteilungsbezogene aus.

Die Einrichtung geht nur, solange es keinen Benutzer gibt; danach ist die Seite 404 und der Code ungültig. Schließt der
erste Vereinsadministrator die Einrichtung ab, ohne Passkey oder Passwort anzulegen (Browser zu, mehr als 30 Minuten),
ist die Seite weg und niemand kann sich anmelden. Rettung:

```bash
docker exec portal python manage.py invite du@example.org --admin --no-mail   # Link steht in der Ausgabe
```

Die Demodaten des fiktiven „TSV Musterstadt“ (`manage.py seed_demo`) sind nur für Entwicklung, Vorführung und die
E2E-Tests. Der Befehl läuft nur mit `PORTAL_DEBUG=true` oder `--force` und nur in ein Portal ohne Vereinsdaten; ein
Vereinsadministrator aus der Einrichtung darf schon existieren. In Produktion nie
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

## Inbetriebnahme

Reihenfolge für ein neues Portal, nach „Erster Start“:

1. **Einrichtung** abschließen und Passkey oder Passwort anlegen.
2. **Mail-Versand zuerst einrichten** („Verein“ → „E-Mail-Versand“) und mit „Testmail senden“ prüfen. Ohne ihn gehen
   keine Einladungen raus, und Nachrichten zur Löschung werden nicht zugestellt: Diese Löschungen warten dann.
3. **Branding:** Name, Logo, App-Icon, Farben und Kontakt unter „Verein“.
4. **Abteilungen** anlegen.
5. **CSV-Import** unter „Personen“. Ausgetretene vorher aus der Datei nehmen. Jede Zeile braucht einen Grund für die
   Speicherung (Vereinsmitgliedschaft, sonst danach Rolle oder Vertretung eintragen), siehe unten.
6. **Datenschutzhinweis:** „Datenschutzerklärung“ und „Datenschutzhinweis für Gäste“ unter „Verein“ → „Allgemein“.
7. **Erste Einladungen** verschicken, zuerst an wenige Personen.

### Erster nächtlicher Lauf mit Bestandsdaten

**Vor dem ersten Lauf prüfen.** Er läuft zur Backup-Uhrzeit (Standard 02:00) nach dem Backup, also meist in der Nacht
nach dem Import.

- **Alle Personen ohne Grund für die Speicherung werden vorgemerkt und angeschrieben.** Gelöscht wird frühestens einen
  Monat nach der Nachricht. Ohne Empfänger (kein Benutzer, keine E-Mail-Adresse) gibt es keine Nachricht.
- **Vertretungen bereits Volljähriger enden ohne Vorankündigung.** Wer dadurch keinen Grund mehr hat, wird gleich mit
  vorgemerkt.
- Importiere deshalb erst, wenn Mitgliedschaften, Rollen und Vertretungen stimmen, und ergänze Fehlendes am selben Tag.
- Nach dem Lauf die Personenliste mit dem Filter „Löschung vorgemerkt“ durchsehen. Trägst du bis zum Löschdatum einen
  Grund nach, hebt der nächste Lauf die Vormerkung auf. Die Mail ist dann aber schon verschickt.

## Fristen und Löschen

Die Fristen sind fest im Code, es gibt keine Variablen dafür ([ADR 0018](adr/0018-datenschutz-auskunft-und-loeschen.md)).

| Was | Frist |
|---|---|
| Person ohne Grund für die Speicherung | 3 Monate nach dem Wegfall, mindestens 1 Monat nach der Nachricht |
| Gast | 90 Tage nach dem letzten Termin, unbestätigt 24 Stunden |
| Vertretung | endet am 18. Geburtstag, Vorankündigung einen Monat vorher |
| Abrechnungen, Stundensätze | mit der Person; Löschung wartet auf Freigabe und bis Ende des Folgemonats danach |
| Erklärungen, Nachweise, Einwilligungen | eigene Fristen, spätestens mit der Person |
| Mitgliedsanträge | unbestätigt 7 Tage, abgelehnt 3 Monate, angenommen auf die Entscheidung reduziert |
| SEPA-Mandate | mit der Person; Löschung wartet bis 14 Monate nach dem Ende des Mandats |
| Änderungsprotokoll | 1 Jahr |
| Datenbank-Backups in `/data/backups/` | `PORTAL_BACKUP_KEEP_DAYS` (14 Tage) |
| Volume-Backup | nach dessen eigener Aufbewahrung |

- Die Kasse bewahrt die Belege der Abrechnungen selbst auf. Sie exportiert PDF und CSV eines Monats **bis zum Ende des
  Monats nach der Freigabe**; danach kann die Person samt Abrechnungen gelöscht sein.
- Ist der Mail-Versand gestört, warten Löschungen mit Empfänger. In der Personenliste steht dann „Löschung wartet auf
  Zustellung der Nachricht“. Das Portal versucht es jede Nacht erneut.

## Bankdaten und Geheimschlüssel

> **Ohne den passenden Geheimschlüssel sind alle Bankdaten unlesbar.** Exportiere ihn und bewahre ihn zu jeder
> Sicherung auf.

- **Was verschlüsselt ist:** IBAN und Kontoinhaber stehen mit dem Geheimschlüssel des Portals verschlüsselt in der
  Datenbank ([ADR 0022](adr/0022-mitgliedschaft.md)): in den SEPA-Mandaten und in den Mitgliedsanträgen (offene;
  abgelehnte noch 3 Monate; angenommene, bis der tägliche Job sie auf die Entscheidung reduziert).
  BIC, Mandatsreferenz und Mandatstext sind nicht verschlüsselt. Es gibt keinen eigenen Schlüssel für Bankdaten und
  keinen Weg, sie ohne den Schlüssel wiederherzustellen.
- **Exportieren:** „Verein“ → „Schlüssel“ → **Exportieren** (siehe unten), bevor du die erste Bankverbindung erfasst,
  und nach jedem Wechsel erneut. Bewahre die Datei sicher und getrennt vom Speicherort der Backups auf.
- **Nicht wechseln:** Ändere `PORTAL_SECRET_KEY` bzw. `/data/secret_key` nicht und importiere keinen fremden Schlüssel.
  Das Portal verschlüsselt vorhandene Bankdaten nicht neu. Nach einem Wechsel zeigt es „Bankdaten nicht lesbar
  (Geheimschlüssel geändert)“; im SEPA-Export bleiben Kontoinhaber und IBAN leer, die Spalte „Hinweis“ nennt den Grund.
  Die Werte lassen sich wieder lesen, sobald der alte Schlüssel zurück ist. Sonst müssen die Mandate neu erfasst
  werden.
- **Umzug von der Variable auf die Datei oder zurück:** immer denselben Wert übernehmen (siehe unten).
- **Exporte:** Der SEPA-Export (Excel) enthält volle IBANs unverschlüsselt. Er liegt nicht im Portal; wer ihn
  herunterlädt, ist dafür verantwortlich.

## Geheimschlüssel

- **Woher:** Ist `PORTAL_SECRET_KEY` gesetzt, gilt die Variable. Sonst liest das Portal `/data/secret_key`
  (`PORTAL_DATA_DIR`). Fehlt die Datei, erzeugt es beim Start einen zufälligen Schlüssel und legt ihn mit Rechten 600
  an; starten mehrere Prozesse gleichzeitig, entsteht genau einer. Mit `PORTAL_DEBUG=true` ohne Variable gilt ein
  fester Entwicklungsschlüssel. Ist das Datenverzeichnis nicht beschreibbar oder die Datei ungültig, startet das Portal
  nicht und nennt den Grund im Log (nie den Schlüssel).
- **Wozu:** Sitzungen, Links in Mails (Einladung, Anmeldecode), das verschlüsselte SMTP-Passwort und die
  verschlüsselten Bankdaten (siehe oben) hängen am Schlüssel. Ein neuer Schlüssel meldet alle ab, alte Links gelten
  nicht mehr, das SMTP-Passwort muss neu eingegeben werden, und die Bankdaten sind unlesbar. Die Datenbank allein hilft also nicht weiter: Zu einer alten Datenbank gehört ihr Schlüssel.
- **Im Portal:** Unter „Verein“ → „Schlüssel“ sieht der Vereinsadministrator nach erneuter Anmeldung, woher der
  Schlüssel kommt (nie den Schlüssel selbst). **Exportieren** lädt ihn als `secret-key-JJJJ-MM-TT.txt` herunter;
  bewahre die Datei sicher und getrennt von den Backups auf. **Importieren** schreibt einen exportierten Schlüssel
  nach `/data/secret_key` (die bisherige Datei bleibt als `secret_key.bak`). Danach startet das Portal sich selbst
  neu: Es schickt Gunicorn ein `SIGHUP`, der Worker startet neu und lädt den Schlüssel (Container und Volume bleiben,
  alle werden abgemeldet; `PORTAL_GUNICORN_MASTER_PID` setzt Gunicorn dafür selbst, nicht von Hand setzen). Das geht
  nur unter Gunicorn wie im Image; sonst (z. B. `runserver`) fordert die Seite zum Neustart von Hand auf. Bis der neue
  Schlüssel geladen ist, ist der Export gesperrt. Export, Import und Neustart stehen im Änderungsprotokoll, ohne den
  Schlüssel. Kommt der Schlüssel aus der Variable oder aus dem Entwicklungsmodus, sind beide gesperrt.
- **Backups:** Das Volume-Backup enthält `/data/secret_key` und damit Schlüssel und verschlüsseltes Passwort beisammen;
  schütze es entsprechend. Die Datenbank-Backups unter `/data/backups/` enthalten den Schlüssel nicht.
- **Variable trotzdem setzen**, wenn der Schlüssel bewusst außerhalb des Volumes und seiner Backups liegen soll (etwa
  als Secret der Container-Plattform), wenn mehrere Container mit eigenen Volumes denselben Schlüssel brauchen, oder
  in Tests und der CI. Erzeugen zum Beispiel mit `openssl rand -base64 48`. Wer von der Variable auf die Datei
  wechseln will, schreibt den bisherigen Wert vorher nach `/data/secret_key` (Rechte 600) und entfernt dann die
  Variable; sonst gilt ein neuer Schlüssel.
- **Alte Datenbank in neuem Container:**
  1. Im alten Portal unter „Verein“ → „Schlüssel“ **Exportieren** (oder `secret_key` aus dem Volume-Backup nehmen).
  2. Neuen Container ohne `PORTAL_SECRET_KEY` mit leerem Volume starten und einrichten, oder gleich die alte
     Datenbank nach `/data/portal.sqlite3` legen (Wiederherstellen wie unter „Backup und Wiederherstellung“).
  3. Unter „Verein“ → „Schlüssel“ die Datei **importieren**, alternativ die Datei als `/data/secret_key` (Rechte 600)
     ins Volume legen.
  4. Das Portal startet nach dem Import von selbst neu; nur wenn die Datei von Hand ins Volume gelegt wurde, den
     Container neu starten. Danach gelten der alte Schlüssel, das gespeicherte SMTP-Passwort und noch gültige Links
     wieder; alle melden sich neu an.

## Backup und Wiederherstellung

- Täglich um 02:00 schreibt die App `portal-JJJJ-MM-TT.sqlite3` nach `/data/backups/` (14 Tage). Sofort-Backup:
  `docker exec portal python manage.py backup_db`. Geplant: Mit dem Produktions-Stack sichert ein Volume-Backup
  das ganze Volume um 02:30; bis dahin gibt es keine Sicherung außerhalb des Volumes.
- Die Backups enthalten nur die Datenbank. Logos, App-Icon und Piktogramme liegen unter `/data/uploads/`, Anhänge von
  Veranstaltungen unter `/data/uploads/anhaenge/`, Dateien zu Nachweisen unter `/data/uploads/nachweise/`. `backup_db`
  sichert sie nicht, nur das Backup des ganzen Volumes. Sichere deshalb das Volume. Das Volume-Backup enthält damit
  personenbezogene Dokumente; schütze es entsprechend. Löschen und Aufbewahrungsfristen des Portals wirken nicht
  rückwirkend auf Backups: Gelöschte Daten stehen darin, bis das Backup abläuft. Lege die Aufbewahrung des
  Volume-Backups fest und nenne sie in der Datenschutzerklärung. Die Datenbank sichert auch die Texte und Farben des Vereins.
- Den Geheimschlüssel (`/data/secret_key`) enthält nur das Volume-Backup, nicht `backup_db`. Wer nur eine Datenbank
  wiederherstellt, braucht den passenden Schlüssel dazu (Export unter „Verein“ → „Schlüssel“, siehe „Geheimschlüssel“).
  Ohne ihn sind alle Bankdaten unlesbar.
- Vor Migrationen: Startet ein neues Image mit offenen Datenbank-Migrationen, schreibt der Container vorher
  `portal-vor-migration-<Zeitpunkt>-<Version>.sqlite3` nach `/data/backups/`. Ohne offene Migrationen
  (normaler Neustart) entsteht keins. Sobald danach ein reguläres Backup geschrieben ist (nachts oder per
  `backup_db`), lief die neue Version und das Vor-Migration-Backup wird gelöscht. Schlägt eine Migration fehl, startet
  der Container nicht; zurück geht es dann mit dem alten Image und diesem Backup (Wiederherstellen wie unten).
- Nach dem Wiederherstellen eines älteren Stands sind seither gelöschte Personen wieder da. Wer auf Wunsch gelöscht
  wurde, muss erneut gelöscht werden. Sieh dir vorher in der technischen Verwaltung die Einträge „Person gelöscht“ an
  und notiere, wen es betrifft; sie nennen nur die interne Nummer.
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

## Anhänge und öffentliche Links

- **Größe der Anfragen:** Anhänge und Dateien zu Nachweisen dürfen 10 MB groß sein. Der Reverse-Proxy (und alles davor) muss Anfragen von
  mindestens 10 MB plus Puffer annehmen, zum Beispiel 12 MB. Sonst scheitert das Hochladen schon dort.
- **Adresse:** Anmeldelink, Gast-Seite, Kalender-Abo und QR-Codes enthalten `PORTAL_BASE_URL`. Stimmt sie nicht,
  führen die Links ins Leere. Wechselt die Adresse, müssen Kalender neu abonniert, Links neu verteilt und Aushänge neu
  gedruckt werden.
- **Ohne Anmeldung erreichbar** sein müssen `/gaeste/anmelden/…`, `/gast/…`, `/extern/…`, `/kalender/….ics` und
  die statischen Dateien samt Branding. Eine vorgeschaltete Zugangskontrolle am Proxy würde Gäste und Kalender
  aussperren.
- Diese Adressen enthalten geheime Schlüssel. Gib Zugriffslogs des Proxys nicht weiter.

## Push-Benachrichtigungen (VAPID)

Push-Benachrichtigungen brauchen ein Schlüsselpaar. Ohne Variablen erzeugt das Portal es beim ersten Bedarf und
speichert es in der Datenbank; es wandert mit Datenbank-Backups mit und lässt sich nicht exportieren. Nur wenn das
Paar bewusst außerhalb der Datenbank liegen soll, einmal erzeugen und als `PORTAL_VAPID_PUBLIC_KEY` und
`PORTAL_VAPID_PRIVATE_KEY` setzen (beide haben dann Vorrang):

```bash
docker exec portal python manage.py generate_vapid_keys
```

Den privaten Schlüssel nie ins Repo legen. Wechselt das Paar (auch beim Wechsel zwischen Variablen und Datenbank),
funktionieren die bisherigen Abos nicht mehr; die Benutzer schalten sie unter „Meine Anmeldung“ neu ein.

## Mail

Das Portal versendet Einladungen, Anmeldecodes, Hinweise zur Sicherheit des Zugangs, Bestätigungen für E-Mail-Adressen
und Benachrichtigungen. Server, Port, Verschlüsselung (STARTTLS, SSL/TLS oder Keine), Benutzername, Passwort und
Absenderadresse pflegt der Vereinsadministrator unter „Verein“ → „E-Mail-Versand“ ([ADR 0007](adr/0007-einrichtung-und-mail-versand-im-portal.md)).
Die Absenderadresse muss beim Mail-Anbieter erlaubt sein. Der Absendername und die Fußzeile stehen unter „Verein“ →
„Allgemein“; ohne Absendername gilt der Vereinsname.

- **Testmail:** „Testmail senden“ im Menü „Weitere Aktionen“ schickt eine Mail an die Adresse des Vereinsadministrators und
  zeigt die Fehlermeldung des Servers.
- **Passwort:** liegt verschlüsselt in der Datenbank (mit dem Geheimschlüssel) und wird nie angezeigt. Nach einem
  Wechsel des Geheimschlüssels gehen keine Mails raus, bis das Passwort neu eingegeben ist; die Seite weist darauf hin.
- **Fehler im Alltag:** Ein nicht erreichbarer Server bricht nichts ab. Das Portal vermerkt den Fehler im Container-Log
  („Mail-Versand fehlgeschlagen“), die Mail geht verloren. Ausnahme: Die Nachricht zur Löschung holt das Portal nach
  (siehe „Fristen und Löschen“).
- **Nicht eingerichtet:** Ohne Einstellung werden Mails verworfen (Hinweis im Log). Mit `PORTAL_DEBUG=true` gehen sie auf
  die Konsole.
- **Tests:** `PORTAL_TEST_MAIL_DIR` schreibt Mails als Dateien und ignoriert die Einstellung des Vereins.
- **Datenbank-Backup:** Es enthält das verschlüsselte Passwort; zum Wiederherstellen auf einem anderen Server wird
  derselbe Geheimschlüssel gebraucht (Export und Import unter „Verein“ → „Schlüssel“, siehe „Geheimschlüssel“).

## Überwachung

- `GET /healthz` (Docker-Healthcheck im Image).

## Einmalige Einstellungen auf GitHub

1. **Default-Branch** auf `main` stellen (Settings → General). Entwicklung über Pull Requests nach `main`.
2. **Renovate-App** für das Repo freischalten (Renovate-Konfiguration liegt im Repo).
3. Nach dem ersten Release das Paket `sport-club-portal` unter Packages auf **public** stellen.
