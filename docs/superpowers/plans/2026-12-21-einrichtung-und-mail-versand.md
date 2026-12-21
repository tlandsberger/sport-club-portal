# Einrichtung und Mail-Versand in der Oberfläche – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans
> to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Der erste Vereinsadministrator richtet das Portal über eine Einrichtungsseite mit Code aus dem Container-Log
ein, und der Mail-Versand wird unter „Verein“ gepflegt statt über Umgebungsvariablen.

**Architecture:** Ein Singleton `MailSettings` in `portal.club` mit verschlüsseltem Passwort; ein eigenes Mail-Backend
`portal.club.mail.PortalEmailBackend` entscheidet bei jedem Versand, wohin die Mail geht. Die Einrichtung lebt in
`portal.accounts` (Modell `SetupCode`, Befehl `setup_code`, Middleware, Views) und nutzt die vorhandene
Einrichtungs-Sitzung der Einladungen für Passkey bzw. Passwort.

**Tech Stack:** Django 6.1 (`MAILERS`), django-allauth, `cryptography` (Fernet, schon installiert), pytest,
Playwright + axe.

**Spec:** `docs/superpowers/specs/2026-12-21-etappe-2-veranstaltungen-design.md`, Abschnitt 4 „Vorab, eigener kleiner
PR – Einrichtung und Mail-Versand in der Oberfläche“.

## Global Constraints

- Alles aus `CLAUDE.md`: Deutsch in Oberfläche (Du-Form), Doku, Commits; Code-Bezeichner englisch; Rechte über
  `portal/people/rights.py`; Audit über `portal.core.audit.log`; jedes neue Modell in `admin.py` über `PortalAdmin`,
  Geheimnisse als `secret_fields`; DaisyUI/CSP-Regeln; Seiten erweitern `layouts/page.html`; keine Inline-Skripte.
- Mail-Versand: Felder Server, Port, Verschlüsselung (STARTTLS, SSL/TLS, keine), Benutzername, Passwort,
  Absenderadresse. Nur Vereinsadministratoren. „Testmail senden“ an die eigene Adresse mit Fehlermeldung des Servers.
- Passwort verschlüsselt gespeichert, Schlüssel abgeleitet aus `PORTAL_SECRET_KEY`, nie angezeigt; leeres Feld behält
  das bisherige. Protokoll nennt das Passwort nur als „geändert“.
- Ohne Einrichtung gehen Mails nicht raus; Vereinsadministratoren sehen einen Hinweis.
- Einrichtungscode: solange es **keinen Benutzer** gibt; ins Container-Log; nach dem ersten Benutzer ist die Seite 404
  und der Code ungültig. Einrichtung protokolliert.
- Entfällt ersatzlos: `PORTAL_INITIAL_ADMIN_EMAIL`, `PORTAL_EMAIL_HOST`, `PORTAL_EMAIL_PORT`, `PORTAL_EMAIL_USER`,
  `PORTAL_EMAIL_PASSWORD`, `PORTAL_EMAIL_USE_TLS`, `PORTAL_EMAIL_FROM`, `PORTAL_EMAIL_FILE_PATH`, `bootstrap_admin`,
  `ensure_initial_admin`, `settings.INITIAL_ADMIN_EMAIL`.
- Neu nur für Tests: `PORTAL_TEST_MAIL_DIR` (Mails als Dateien, Vereinseinstellung wird ignoriert).
- Commits: ein Commit je Aufgabe, Fix-Runden als `--fixup` und danach autosquash (CLAUDE.md).

## Review Focus

1. **`PORTAL_SECRET_KEY` gewechselt:** Das gespeicherte Passwort lässt sich nicht mehr entschlüsseln. Erwartet: kein
   Absturz, Mails gehen nicht raus, die Seite „E-Mail-Versand“ sagt „Passwort bitte neu eingeben“ (Task 1, 2).
2. **Zwei Browser rufen die Einrichtung gleichzeitig auf:** Nur einer darf Vereinsadministrator werden. Erwartet: der
   zweite Abschluss scheitert sauber mit Hinweis, kein zweiter Benutzer (Task 3).
3. **Container-Neustart vor Abschluss:** Ein neuer Code ersetzt den alten; der alte gilt nicht mehr (Task 3).
4. **Code mit Kleinbuchstaben, Leerzeichen oder ohne Bindestriche eingegeben:** Erwartet: wird angenommen (Task 3).
5. **SMTP-Server nicht erreichbar beim täglichen Versand:** Erwartet: Fehler im Log, keine Exception im Request, die
   Benachrichtigung über Push-Benachrichtigung bleibt unberührt (Task 1).

---

### Task 1: Mail-Einstellungen und Mail-Backend

**Files:**
- Create: `portal/club/mail.py`, `portal/club/tests/test_mail.py`, Migration in `portal/club/migrations/`
- Modify: `portal/club/models.py`, `portal/club/admin.py`, `portal/club/services.py` (`mail_sender`),
  `portal/settings.py`, `conftest.py` (nur falls nötig)

**Interfaces:**
- Produces:
  - `class MailSecurity(models.TextChoices)`: `STARTTLS = "starttls"`, `SSL = "ssl"`, `NONE = "none"`
  - `class MailSettings(models.Model)` (Singleton `pk=1`, `MailSettings.load()`): `host: CharField(blank)`,
    `port: PositiveIntegerField(default=587)`, `security` (Standard `starttls`), `username: CharField(blank)`,
    `password_encrypted: TextField(blank)`, `from_address: EmailField(blank)`, `updated_at`.
    Methoden `set_password(raw: str) -> None`, `get_password() -> str | None` (`None` = nicht entschlüsselbar),
    Property `is_configured -> bool` (Host und Absenderadresse gesetzt, Passwort entschlüsselbar oder leer).
  - `portal.club.mail.smtp_backend(cfg: MailSettings, *, fail_silently: bool = False) -> EmailBackend`
  - `portal.club.mail.PortalEmailBackend` (Backend für `MAILERS["default"]`)
  - `portal.club.services.mail_sender() -> str` (Absendername des Vereins + `MailSettings.from_address`, Fallback
    `portal@localhost`)

- [ ] **Step 1: Tests schreiben** in `portal/club/tests/test_mail.py`:
  - `test_password_round_trip`: `cfg.set_password("geheim")`, `cfg.save()`; `password_encrypted` enthält nicht
    `"geheim"`; `MailSettings.load().get_password() == "geheim"`.
  - `test_password_unreadable_after_secret_key_change(settings)`: setzen, dann `settings.SECRET_KEY = "anders"` →
    `get_password() is None` und `is_configured is False`.
  - `test_smtp_backend_options`: für `starttls` → `use_tls is True, use_ssl is False`; `ssl` → umgekehrt; `none` →
    beide `False`; `host`, `port`, `username`, `password`, `timeout == 20` übernommen.
  - `test_test_mail_dir_wins(settings, tmp_path)`: `settings.TEST_MAIL_DIR = tmp_path`, konfigurierte
    `MailSettings`; Versand über `PortalEmailBackend` schreibt eine Datei in `tmp_path`, kein SMTP.
  - `test_unconfigured_drops_with_warning(settings, caplog)`: ohne Konfiguration, `DEBUG=False` →
    `send_messages` gibt `0` zurück, Warnung mit Betreff und Empfängern im Log, nicht mit dem Text.
  - `test_debug_without_settings_uses_console(settings, capsys)`: `DEBUG=True`, unkonfiguriert → Ausgabe auf stdout.
  - `test_smtp_error_is_logged_not_raised(caplog)`: `smtp_backend(...).send_messages` per `monkeypatch` wirft
    `smtplib.SMTPException` → `PortalEmailBackend(fail_silently=True).send_messages` gibt `0`, Fehler im Log.
  - `test_mail_sender_uses_from_address`: `Club.mail_sender_name="TSV Musterstadt"`,
    `from_address="portal@musterstadt.example"` → `"TSV Musterstadt <portal@musterstadt.example>"`.
- [ ] **Step 2:** `uv run pytest portal/club/tests/test_mail.py -q` → FAIL (Import-Fehler).
- [ ] **Step 3: Umsetzen.**
  - Fernet-Schlüssel: `base64.urlsafe_b64encode(hashlib.sha256(b"portal-mail-settings:" + SECRET_KEY.encode()).digest())`;
    `InvalidToken` → `None`.
  - `PortalEmailBackend.send_messages`: Reihenfolge `settings.TEST_MAIL_DIR` → Datei-Backend; `MailSettings`
    konfiguriert → `smtp_backend`; sonst `settings.DEBUG` → Konsole; sonst Warnung und `0`. Konfiguration bei jedem
    Aufruf frisch laden (kein Cache), damit Änderungen sofort gelten.
  - `settings.py`: alle `PORTAL_EMAIL_*` und `INITIAL_ADMIN_EMAIL` aus dem Mail-Block entfernen (Letzteres in Task 3),
    `TEST_MAIL_DIR = env("TEST_MAIL_DIR")`, `MAILERS = {"default": {"BACKEND": "portal.club.mail.PortalEmailBackend"}}`,
    `DEFAULT_FROM_EMAIL = "portal@localhost"` (nur Fallback). Kommentar ohne Anbieternamen.
  - `MailSettings` in `admin.py` registrieren, `password_encrypted` als `secret_fields`.
  - Migration erzeugen.
- [ ] **Step 4:** `uv run pytest portal/club -q` → PASS; `PORTAL_SECRET_KEY=ci uv run python manage.py makemigrations --check --dry-run` → keine Änderungen.
- [ ] **Step 5:** Commit `feat: Mail-Versand als Vereinseinstellung mit eigenem Backend`.

### Task 2: Seite „E-Mail-Versand“ unter „Verein“

**Files:**
- Create: `portal/club/templates/club/settings_mail.html`, `portal/club/tests/test_mail_views.py`
- Modify: `portal/club/views.py`, `portal/club/urls.py`, `portal/club/forms.py`, `portal/club/services.py`,
  `portal/club/templates/club/_tabs.html`, `portal/club/templates/club/_warnings.html` (oder der bestehende Ort für
  Hinweise an Vereinsadministratoren), `portal/core/navigation.py` falls Hinweise dort gesammelt werden

**Interfaces:**
- Consumes: Task 1 (`MailSettings`, `smtp_backend`, `mail_sender`).
- Produces:
  - URL `verein/e-mail/` → `name="club_mail"`, Reiter `tab == "mail"` „E-Mail-Versand“ (nur `is_club_admin`)
  - URL `verein/e-mail/test/` (POST) → `name="club_mail_test"`
  - `services.save_mail_settings(cfg: MailSettings, data: dict, password: str, by: User) -> None` (Audit
    `Area.CLUB`, Aktion `mail_settings`, Änderungen per `diff` ohne Passwort, bei neuem Passwort Zusatz
    „Passwort geändert“)
  - `services.send_test_mail(to: str) -> str | None` (`None` = gesendet, sonst Fehlermeldung des Servers; nutzt
    `smtp_backend` direkt, damit `TEST_MAIL_DIR` und Konsole hier nicht greifen – unkonfiguriert: Meldung
    „Der Mail-Versand ist noch nicht eingerichtet.“)
  - `services.mail_needs_setup() -> bool` (nicht `is_configured` und kein `TEST_MAIL_DIR`)

- [ ] **Step 1: Tests schreiben** in `portal/club/tests/test_mail_views.py`:
  - `test_only_club_admin`: Vereinsleiter, Abteilungsadministrator, Mitglied → 404 auf `club_mail` und
    `club_mail_test`; Vereinsadministrator → 200.
  - `test_save_keeps_password_when_empty`: speichern mit Passwort, dann ohne → `get_password()` unverändert.
  - `test_password_never_rendered`: Antwort enthält das Passwort nicht, Feld ist leer, Hilfetext „Leer lassen, um das
    gespeicherte Passwort zu behalten.“ erscheint nur, wenn eins gespeichert ist.
  - `test_audit_without_password`: `AuditEntry` mit `action="mail_settings"`, Text enthält „Passwort geändert“, nicht
    den Wert.
  - `test_test_mail_success(monkeypatch)`: `smtp_backend` liefert `locmem`-Backend → Erfolgsmeldung
    „Testmail an … gesendet.“, Mail an `request.user.email`.
  - `test_test_mail_error_shows_server_message(monkeypatch)`: Backend wirft `smtplib.SMTPAuthenticationError(535,
    b"Authentication failed")` → `alert-error` mit „Authentication failed“.
  - `test_hint_for_club_admin_when_unconfigured`: Startseite zeigt Vereinsadministratoren „Der Mail-Versand ist noch
    nicht eingerichtet.“ mit Link auf `club_mail`; anderen nicht; nach Einrichtung nicht mehr.
  - `test_unreadable_password_hint(settings)`: nach Wechsel von `SECRET_KEY` zeigt die Seite
    „Das gespeicherte Passwort lässt sich nicht mehr lesen. Bitte gib es neu ein.“
- [ ] **Step 2:** Tests laufen lassen → FAIL.
- [ ] **Step 3: Umsetzen.** Formular: Server, Port, Verschlüsselung (Radio), Benutzername, Passwort
  (`PasswordInput(render_value=False)`, `autocomplete="new-password"`), Absenderadresse. Hauptaktion „Speichern“,
  „Testmail senden“ als zweite Aktion im Menü „Weitere Aktionen“ (POST-Formular). Port-Vorschlag je Verschlüsselung
  ohne JavaScript nicht nötig. `npm run css` nach neuen Klassen.
- [ ] **Step 4:** `uv run pytest portal/club -q` → PASS.
- [ ] **Step 5:** Commit `feat: E-Mail-Versand unter „Verein“ einstellen und testen`.

### Task 3: Einrichtung beim ersten Start

**Files:**
- Create: `portal/accounts/setup.py`, `portal/accounts/management/commands/setup_code.py`,
  `portal/accounts/templates/accounts/initial_setup_code.html`, `portal/accounts/templates/accounts/initial_setup.html`,
  `portal/accounts/tests/test_initial_setup.py`, Migration in `portal/accounts/migrations/`
- Modify: `portal/accounts/models.py`, `portal/accounts/admin.py`, `portal/accounts/middleware.py`,
  `portal/accounts/urls.py`, `portal/accounts/views.py`, `portal/accounts/services.py`,
  `portal/accounts/templates/accounts/setup_login.html`, `portal/settings.py` (Middleware, `INITIAL_ADMIN_EMAIL` weg),
  `docker-entrypoint.sh`, `portal/people/management/commands/seed_demo.py` (Docstring/Kommentar), Tests mit
  `INITIAL_ADMIN_EMAIL`/`ensure_initial_admin`
- Delete: `portal/accounts/management/commands/bootstrap_admin.py`, `ensure_initial_admin` in `services.py`

**Interfaces:**
- Consumes: `services.invite(person, email, by, *, send=False)`, `services.accept(invitation, request)`,
  `services.SETUP_SESSION_KEY`, `people.services.create_person`, `people.services.assign_role`, `Club.load()`.
- Produces:
  - `class SetupCode(models.Model)`: `code_hash: CharField(64)`, `created_at`, `failed_attempts: PositiveIntegerField`,
    `locked_until: DateTimeField(null)`. Höchstens ein Datensatz.
  - `setup.needs_setup() -> bool` (`not User.objects.exists()`)
  - `setup.new_code() -> str` – löscht alte Codes, speichert SHA-256 des normalisierten Codes, gibt den Code im Format
    `XXXX-XXXX-XXXX` zurück (12 Zeichen aus `23456789ABCDEFGHJKMNPQRSTUVWXYZ`, `secrets.choice`).
  - `setup.check_code(raw: str) -> bool` – normalisiert (Großschreibung, ohne Leerzeichen und Bindestriche),
    `hmac.compare_digest`; nach 5 Fehlversuchen 15 Minuten Sperre (`locked_until`), dann wieder 5 Versuche.
  - `setup.complete(request, *, club_name, club_short_name, first_name, last_name, email) -> User` – in einer
    Transaktion; als erster Schritt wird der Code **verbraucht** (`SetupCode.objects.filter(pk=…).delete()`), und nur
    wer dabei genau eine Zeile löscht, macht weiter (SQLite kennt kein `select_for_update`; das DELETE serialisiert
    zwei gleichzeitige Abschlüsse). Danach erneut `needs_setup()` prüfen; legt Club-Name/Kurzname, Person, Benutzer, Rolle `club_admin` an, protokolliert
    (`Area.ACCOUNTS`, Aktion `initial_setup`), startet die Einrichtungs-Sitzung über `invite(..., send=False)` und
    `accept`. Wirft `SetupError("Das Portal ist bereits eingerichtet.")`, wenn inzwischen ein Benutzer existiert.
  - URLs: `einrichtung/` → `name="initial_setup"` (Code-Schritt und Daten-Schritt in einer View mit Sitzungsmerker
    `portal_initial_setup_code_ok`), 404 sobald `not needs_setup()`.
  - Middleware `InitialSetupMiddleware`: solange `needs_setup()`, leitet jede Seite außer `initial_setup`, Statik,
    `healthz`, `manifest`, `service_worker`, `offline` und den Einrichtungs-Seiten der Einladung auf `initial_setup` um.
    Erzeugt beim ersten Bedarf einen Code, falls keiner existiert, und loggt ihn (siehe unten).
  - Befehl `manage.py setup_code`: bei `needs_setup()` neuen Code erzeugen, als `WARNING` im Log
    „Einrichtungscode für das Portal: XXXX-XXXX-XXXX (gültig bis zum ersten Benutzer)“ ausgeben **und** den Code allein
    auf stdout schreiben (für CI); sonst Hinweis „Das Portal ist bereits eingerichtet.“ und Exit-Code 0.
  - Sitzungsmerker `portal_initial_setup = True` nach `complete`: `setup_login` blendet „Lieber per Code anmelden“ aus
    und führt mit „Weiter“ zu `club_mail`.

- [ ] **Step 1: Tests schreiben** in `portal/accounts/tests/test_initial_setup.py`:
  - `test_redirects_everything_while_no_user(client)`: `/` und `/personen/` → 302 auf `initial_setup`; `/healthz` 200.
  - `test_code_format_and_hash`: `new_code()` passt auf `^[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}$`;
    Klartext steht nicht in der Datenbank.
  - `test_code_normalised`: `check_code(code.lower().replace("-", " "))` ist `True`.
  - `test_new_code_invalidates_old`: `a = new_code(); new_code(); check_code(a) is False`.
  - `test_lock_after_five_failures(freezer oder timezone-Monkeypatch)`: 5 falsche → 6. auch mit richtigem Code `False`
    bis 15 Minuten vorbei, danach `True`.
  - `test_complete_creates_admin(client)`: Code-Schritt und Daten-Schritt per POST → genau ein `User`, Person mit Rolle
    `club_admin`, `Club.name` gesetzt, `AuditEntry(action="initial_setup")`, Redirect auf `setup_login`, Code gelöscht.
  - `test_second_completion_fails`: nach `complete` nochmals `complete` → `SetupError`, weiterhin ein Benutzer.
  - `test_page_gone_after_setup(client, user)`: mit vorhandenem Benutzer → `initial_setup` 404, keine Umleitung.
  - `test_setup_login_without_code_option(client)`: nach Abschluss zeigt `setup_login` „Lieber per Code anmelden“
    nicht, „Weiter“ verlinkt auf `club_mail`.
  - `test_command_prints_code(capsys)`: `call_command("setup_code")` → stdout passt auf das Format; mit Benutzer →
    „Das Portal ist bereits eingerichtet.“
  - Vorhandene Tests mit `INITIAL_ADMIN_EMAIL`/`ensure_initial_admin` (`test_person_invitations`, `test_accounts`,
    `test_last_admin`, `test_invitations`, `people/tests/test_seed_demo.py`) auf `setup.complete` bzw. direkt angelegte
    Vereinsadministratoren umstellen, ohne ihre Aussage abzuschwächen.
- [ ] **Step 2:** Tests laufen lassen → FAIL.
- [ ] **Step 3: Umsetzen.** Daten-Schritt-Formular: Vereinsname, Kurzname (vorbelegt aus `Club.load()`), Vorname,
  Nachname, E-Mail. `docker-entrypoint.sh`: `bootstrap_admin` durch `setup_code > /dev/null` ersetzen (der Code steht
  dann über das Logging im Container-Log). `seed_demo._has_data` bleibt (erlaubt den ersten Vereinsadministrator),
  Docstring nennt die Einrichtung statt `bootstrap_admin`.
- [ ] **Step 4:** `uv run pytest -q` → PASS (ganze Suite, weil viele Tests umgestellt werden); ruff, mypy,
  `makemigrations --check`.
- [ ] **Step 5:** Commit `feat: Portal beim ersten Start in der Oberfläche einrichten` (kein `!`: keine
  Major-Version, es gibt noch keinen Produktivbetrieb).

### Task 4: E2E, CI und Container

**Files:**
- Create: `e2e/einrichtung.spec.ts`, `e2e/auth.setup.ts` (ersetzt `e2e/global-setup.ts`)
- Modify: `playwright.config.ts`, `e2e/helpers.ts`, `e2e/pages.spec.ts`, `e2e/README.md`, `.github/workflows/ci.yml`,
  `.claude/agents/e2e-runner.md`
- Delete: `e2e/global-setup.ts`

**Interfaces:**
- Consumes: `manage.py setup_code` (stdout = Code), Seite `initial_setup`, `club_mail`, `seed_demo --force`.
- Produces: Playwright-Projekte `einrichtung` (nur `einrichtung.spec.ts`, braucht `PORTAL_SETUP_CODE`), `anmeldung`
  (`auth.setup.ts`: meldet `ADMIN` per Passwort an, speichert `ADMIN_STATE`), `chromium` (abhängig von `anmeldung`,
  ignoriert `einrichtung.spec.ts` und `hilfe.spec.ts`), `hilfe` wie bisher.

- [ ] **Step 1:** `e2e/einrichtung.spec.ts`: leeres Portal → Umleitung auf „Portal einrichten“, axe ohne Verstöße;
  falscher Code → Fehlermeldung; Code aus `PORTAL_SETUP_CODE` → Daten „TSV Musterstadt“/„TSV“, Person „Ada Admin“ mit
  `ADMIN.email` → „Wie möchtest du dich anmelden?“ → Passwort
  `ADMIN.password` setzen → „Weiter“ landet auf „E-Mail-Versand“, axe ohne Verstöße.
- [ ] **Step 2:** Ablauf in CI und `e2e/README.md`: Container ohne `PORTAL_INITIAL_ADMIN_EMAIL`, mit
  `PORTAL_TEST_MAIL_DIR=/data/mails` starten → `PORTAL_SETUP_CODE=$(docker exec portal python manage.py setup_code)` →
  `npx playwright test --project=einrichtung` → `docker exec portal python manage.py seed_demo --force` →
  `npx playwright test` (übrige Projekte). `pages.spec.ts` prüft zusätzlich `verein/e-mail/` mit axe.
- [ ] **Step 3:** `.claude/agents/e2e-runner.md` auf den neuen Ablauf umstellen.
- [ ] **Step 4:** E2E lokal über den Agent `e2e-runner` (Image-Bau-Umweg laut Agent-Datei) → alle grün.
- [ ] **Step 5:** Commit `test: E2E für die Einrichtung beim ersten Start`.

### Task 5: Doku, Hilfe, ADR, CLAUDE.md

**Files:**
- Create: `docs/adr/0007-einrichtung-und-mail-versand-im-portal.md`
- Modify: `docs/adr/README.md`, `docs/adr/0001-technische-grundlagen.md` und `docs/adr/0002-personen-und-rollen.md`
  (Verweis „ersetzt durch 0007“ an den Stellen zum ersten Zugang), `docs/betrieb.md` (Variablen-Tabelle, „Erster
  Start“, Mail-Abschnitt), `docs/ARCHITECTURE.md`, `README.md`, `CLAUDE.md` (Regel „Konfiguration“: Mail-Versand ist
  Vereinseinstellung; Befehle; E2E-Hinweis), `portal/help/templates/help/chapters/verein.html` (Reiter
  „E-Mail-Versand“, Testmail), `portal/help/templates/help/chapters/erste-schritte.html` (Einrichtung beim ersten
  Start), Hilfe-Screenshots per `npm run help:screenshots`

- [ ] **Step 1:** `docs-writer` schreibt ADR 0007 mit diesen Entscheidungen: Einrichtung mit Code aus dem Log statt
  Einladung per Umgebungsvariable (verworfen: Zeitfenster ohne Code, Befehl ohne Oberfläche); Code 12 Zeichen, nur als
  SHA-256, 5 Fehlversuche → 15 Minuten Sperre; Mail-Einstellungen als Singleton mit Fernet-Verschlüsselung aus
  `PORTAL_SECRET_KEY` (Folge: neuer Schlüssel → Passwort neu eingeben); eigenes Backend mit Reihenfolge
  `PORTAL_TEST_MAIL_DIR` → Vereinseinstellung → Konsole bei `PORTAL_DEBUG` → nicht senden.
- [ ] **Step 2:** Übrige Doku und Hilfe anpassen (Oberflächentexte wörtlich aus den Templates), Screenshots erzeugen.
- [ ] **Step 3:** `uv run python scripts/check_neutral.py` und `grep -rn "INITIAL_ADMIN\|PORTAL_EMAIL_\|bootstrap_admin" --exclude-dir=node_modules --exclude-dir=.venv .`
  → nur Treffer in `docs/superpowers/` (historische Entwürfe).
- [ ] **Step 4:** Commit `docs: Einrichtung und Mail-Versand im Portal`.

### Abschluss

- [ ] Prüfkette aus CLAUDE.md vollständig, E2E grün, Gesamtprüfung (Opus) von `git merge-base origin/main HEAD` bis
  `HEAD` ohne offene Critical/Important.
- [ ] Draft-PR gegen `main`; Hinweis in der Beschreibung: Der Entwurf für Etappe 2 ist mit im PR (Commit
  `docs: Entwurf für Etappe 2`).
