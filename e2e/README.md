# E2E-Tests

Die Tests laufen gegen einen echten Portal-Container und im offiziellen Playwright-Container, damit die
Screenshot-Vergleiche lokal und in der CI identisch sind.

```bash
docker build -t sport-club-portal:local .
mkdir -p /tmp/portal-data/mails && chmod -R 777 /tmp/portal-data
docker run -d --name portal-e2e -p 8000:8000 -v /tmp/portal-data:/data \
  -e PORTAL_BASE_URL=http://localhost:8000 -e PORTAL_SECURE_COOKIES=false \
  -e PORTAL_WEBAUTHN_ALLOW_INSECURE_ORIGIN=true -e PORTAL_TEST_MAIL_DIR=/data/mails \
  -e PORTAL_VAPID_PUBLIC_KEY=BG6yQHN5Y2DVbAZArgr83tLM0z-31Qa4vy1sJyJiypo2yQB595zpBIaz7yNjRFQ2y4rGgK67YM0uTLmhpXyKm4k \
  -e PORTAL_VAPID_PRIVATE_KEY=NpBS-KO1521c1ZzXKhffFK06MqwASAsF49FmBaA4XJk \
  sport-club-portal:local
until curl -fsS localhost:8000/healthz >/dev/null; do sleep 2; done
npm ci
PLAYWRIGHT="docker run --rm --network host -v $PWD:/work -v /tmp/portal-data/mails:/mails -w /work -e MAIL_DIR=/mails"
IMAGE=mcr.microsoft.com/playwright:v1.66.1-noble
# 1. Einrichtung des leeren Portals mit dem Code aus dem Log (Projekt einrichtung)
CODE=$(docker exec portal-e2e python manage.py setup_code)
$PLAYWRIGHT -e PORTAL_SETUP_CODE="$CODE" $IMAGE npx playwright test --project=einrichtung
# 2. Demo-Daten (TSV Musterstadt) in das eingerichtete Portal; --force, weil der Container ohne PORTAL_DEBUG läuft
docker exec portal-e2e python manage.py seed_demo --force
# 3. Alle übrigen Projekte (anmeldung, chromium, hilfe)
$PLAYWRIGHT $IMAGE npx playwright test
```

- Ohne `PORTAL_SECRET_KEY` (Standardweg wie im Betrieb) legt das Portal den Geheimschlüssel beim Start als
  `secret_key` im Datenverzeichnis an; „Verein“ → „Schlüssel“ zeigt dann Exportieren und Importieren.
- Jeder Lauf braucht einen frischen Container mit leerem Datenverzeichnis (die Einrichtung geht nur bei einem Portal
  ohne Benutzer, die Specs ändern Daten). `manage.py setup_code` gibt bei leerem Portal nur den Code auf stdout aus.
- **Projekte:** `einrichtung` (`einrichtung.spec.ts`, braucht `PORTAL_SETUP_CODE`, läuft getrennt und ohne die Variable
  übersprungen), `anmeldung` (`auth.setup.ts`: meldet den Vereinsadministrator Ada Admin aus der Einrichtung per
  Passwort an), `chromium` (alle übrigen Specs, hängt von `anmeldung` ab), `hilfe` (zuletzt).
- **Demo-Daten:** `manage.py seed_demo --force` legt den fiktiven Verein „TSV Musterstadt“ mit den Abteilungen
  Leichtathletik und Turnen, je zwei eigenen Feldern und zwölf Personen mit allen Rollen an (eine Vertretung:
  Elternteil Petra Meyer vertritt Mia Meyer). Dazu kommen Arten, Funktionen und Ferien, die wöchentlichen
  Veranstaltungen „Lauftraining“ (Leichtathletik, mit fest eingeteiltem Übungsleiter, Zielgruppe und zwei vergangenen
  Terminen mit Stunden) und „Kinderturnen“ (Turnen) sowie das „Vereinsfest“ des Vereins mit Höchstzahl, eigener Frage
  und Warteliste (Tage relativ zu heute). Für Gäste gibt es „Schnupperturnen“ (Turnen, „Gäste willkommen“, Anmeldelink,
  öffentlicher Anhang), den bestätigten Gast Jonas Jung und den Datenschutzhinweis am Verein; den Schlüssel der
  Gast-Seite lesen die Tests aus der Mail an den Gast (`guestPagePath`), den Anmeldelink von der Seite der
  Veranstaltung (`guestSignupPath`). Für Erklärungen und Nachweise gibt es die Vereinsvorlagen „Ehrenkodex“ und
  „Erweitertes Führungszeugnis“ und die Vorlage „Erste-Hilfe-Kurs“ der Leichtathletik mit einer abgegebenen Erklärung,
  einem eingereichten und einem angenommenen Nachweis und einem bestätigten Führungszeugnis-Vermerk; dafür ist Anja
  Arndt in der Leichtathletik zusätzlich Übungsleiterin. Für Einwilligungen gibt es die Vereinsvorlage „Fotos und
  Veröffentlichung“ (Vereinsmitglieder und Gäste): Petra hat für Mia eingewilligt, Ben hat eingewilligt und widerrufen,
  für Karl ist ein Zettel erfasst, für Jonas Jung hat auf der Gast-Seite Julia Jung eingewilligt. Für den Datenschutz sind
  zwei ausgetretene Personen ohne Benutzer zur Löschung vorgemerkt: Doris Dorn und, mit Löschsperre durch eine
  eingereichte Abrechnung in Turnen, Otto Ortmann. Für den Shop gibt es
  „Trainingsanzug“ und „T-Shirt“ (Leichtathletik) und den „Vereinsschal“, die offene Vereinsrunde „Winter“ mit
  Bestellungen für Mia und Emil, die geschlossene Runde „Herbst“ mit bestätigten, teils bezahlten Bestellungen und eine
  Einzelbestellung für Emil (`portal/shop/demo.py`). Für die Mitgliedschaft gibt es Tarife, Kündigungsregeln,
  Gläubiger-ID, das eingeschaltete Antragsformular, SEPA-Mandate mit Test-IBANs, zwei offene Mitgliedsanträge (Hanna
  Hartmann; Lotta Meyer, von Petra gestellt) und den Austritt von Karl Krüger (`portal/membership/demo.py`). Die Benutzer und ihr Passwort stehen in `e2e/helpers.ts` (`DEMO`,
  `DEMO_PASSWORD`). Ohne Demo-Daten bricht `auth.setup.ts` mit einem Hinweis ab. Läuft Playwright auf einem Rechner
  mit Docker (nicht im Playwright-Container), legt `PORTAL_CONTAINER=portal-e2e` die Demo-Daten im Setup selbst an.
  Ohne `--force` läuft `seed_demo` nur mit `PORTAL_DEBUG=true` und nie in ein Portal mit Daten.
- Die VAPID-Schlüssel sind nur für die Tests (öffentlich bekannt): Sie zeigen die Einstellungen für
  Push-Benachrichtigungen, die Startseite und Referenzbilder erwarten.
- Playwright führt die Specs alphabetisch nacheinander aus. Die Referenzbilder in `visual.spec.ts` hängen nicht von
  der Reihenfolge ab: Specs, die dort gezeigte Demo-Daten ändern, stellen sie wieder her (z. B. Mias Telefonnummer in
  `meine-daten.spec.ts`), und Abschnitte mit Uhrzeiten des Testlaufs bleiben ausgeblendet. `login.spec.ts` legt je
  Lauf eine neue Person an und lässt sich auf demselben Container wiederholen.
- Mails liest der Test aus dem Verzeichnis des Datei-Mail-Backends (`MAIL_DIR`); der Container schreibt sie dank
  `PORTAL_TEST_MAIL_DIR` dorthin, die Mail-Einstellungen des Vereins gelten in Tests nicht.
- Passkeys testet ein virtueller Authenticator von Chromium.
- **Referenzbilder neu erzeugen** (nach gewollten Design-Änderungen): denselben Befehl mit `--update-snapshots`
  und die geänderten Dateien unter `e2e/__screenshots__/` committen. Die Version des Playwright-Images muss zur
  Version von `@playwright/test` in `package.json` passen.
- **Screenshots der Hilfe**: `e2e/hilfe.spec.ts` läuft als Projekt `hilfe` nach allen anderen Tests. Mit
  `-e HELP_SCREENSHOTS=1` im obigen `docker run` und `npx playwright test --project=hilfe` (bzw.
  `npm run help:screenshots`) landen die Bilder in `portal/help/static/help/img/`; die geänderten Dateien committen.
