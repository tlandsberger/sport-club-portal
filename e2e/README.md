# E2E-Tests

Die Tests laufen gegen einen echten Portal-Container und im offiziellen Playwright-Container, damit die
Screenshot-Vergleiche lokal und in der CI identisch sind.

```bash
docker build -t sport-club-portal:local .
mkdir -p /tmp/portal-data && chmod 777 /tmp/portal-data
docker run -d --name portal-e2e -p 8000:8000 -v /tmp/portal-data:/data \
  -e PORTAL_SECRET_KEY=test -e PORTAL_BASE_URL=http://localhost:8000 -e PORTAL_SECURE_COOKIES=false \
  -e PORTAL_WEBAUTHN_ALLOW_INSECURE_ORIGIN=true -e PORTAL_EMAIL_FILE_PATH=/data/mails \
  -e PORTAL_VAPID_PUBLIC_KEY=BG6yQHN5Y2DVbAZArgr83tLM0z-31Qa4vy1sJyJiypo2yQB595zpBIaz7yNjRFQ2y4rGgK67YM0uTLmhpXyKm4k \
  -e PORTAL_VAPID_PRIVATE_KEY=NpBS-KO1521c1ZzXKhffFK06MqwASAsF49FmBaA4XJk \
  -e PORTAL_INITIAL_ADMIN_EMAIL=admin@test.local sport-club-portal:local
# Demo-Daten (TSV Musterstadt) anlegen, sobald der Container läuft; --force, weil der Container ohne PORTAL_DEBUG läuft
until docker exec portal-e2e python manage.py seed_demo --force; do sleep 2; done
npm ci
docker run --rm --network host -v "$PWD":/work -v /tmp/portal-data/mails:/mails -w /work -e MAIL_DIR=/mails \
  mcr.microsoft.com/playwright:v1.66.1-noble npx playwright test
```

- Jeder Lauf braucht einen frischen Container (der erste Administrator nimmt seine Einladung an, die Specs ändern
  Daten).
- **Demo-Daten:** `manage.py seed_demo --force` legt den fiktiven Verein „TSV Musterstadt“ mit den Abteilungen
  Leichtathletik und Turnen, je zwei eigenen Feldern und zwölf Personen mit allen Rollen an (eine Vertretung:
  Elternteil Petra Meyer vertritt Mia Meyer). Die Benutzer und ihr Passwort stehen in `e2e/helpers.ts` (`DEMO`,
  `DEMO_PASSWORD`). Ohne Demo-Daten bricht `global-setup.ts` mit einem Hinweis ab. Läuft Playwright auf einem Rechner
  mit Docker (nicht im Playwright-Container), legt `PORTAL_CONTAINER=portal-e2e` die Demo-Daten im Setup selbst an.
  Ohne `--force` läuft `seed_demo` nur mit `PORTAL_DEBUG=true` und nie in ein Portal mit Daten.
- Die VAPID-Schlüssel sind nur für die Tests (öffentlich bekannt): Sie zeigen die Einstellungen für
  Push-Benachrichtigungen, die Startseite und Referenzbilder erwarten.
- Playwright führt die Specs alphabetisch nacheinander aus. Die Referenzbilder in `visual.spec.ts` hängen nicht von
  der Reihenfolge ab: Specs, die dort gezeigte Demo-Daten ändern, stellen sie wieder her (z. B. Mias Telefonnummer in
  `meine-daten.spec.ts`), und Abschnitte mit Uhrzeiten des Testlaufs bleiben ausgeblendet. `login.spec.ts` legt je
  Lauf eine neue Person an und lässt sich auf demselben Container wiederholen.
- Mails liest der Test aus dem Verzeichnis des filebased-Mail-Backends (`MAIL_DIR`).
- Passkeys testet ein virtueller Authenticator von Chromium.
- **Referenzbilder neu erzeugen** (nach gewollten Design-Änderungen): denselben Befehl mit `--update-snapshots`
  und die geänderten Dateien unter `e2e/__screenshots__/` committen. Die Version des Playwright-Images muss zur
  Version von `@playwright/test` in `package.json` passen.
- **Screenshots der Hilfe**: `e2e/hilfe.spec.ts` läuft als Projekt `hilfe` nach allen anderen Tests. Mit
  `-e HELP_SCREENSHOTS=1` im obigen `docker run` und `npx playwright test --project=hilfe` (bzw.
  `npm run help:screenshots`) landen die Bilder in `portal/help/static/help/img/`; die geänderten Dateien committen.
