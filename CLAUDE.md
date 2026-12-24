# CLAUDE.md – sport-club-portal

Vereinsneutrales Vereinsportal für Ein- und Mehrspartenvereine (Django, eine App pro Fachbereich).

| Was | Wo |
|---|---|
| Fachlicher Entwurf, Etappen | `docs/superpowers/specs/` |
| Umsetzungspläne | `docs/superpowers/plans/` |
| Architektur | `docs/ARCHITECTURE.md` |
| Entscheidungen | `docs/adr/` |
| Betrieb, `PORTAL_*`-Variablen | `docs/betrieb.md` |
| Sub-Agenten | `.claude/agents/` |

Diese Datei hat Vorrang vor den Vorlagen der Superpowers-Skills. Wo ein Skill etwas anderes sagt (committen,
Branch, Sprache, PR), gilt diese Datei.

## Arbeitsweise mit Superpowers

Die Hauptsitzung läuft mit Opus (`.claude/settings.json`) und arbeitet nach den Superpowers-Skills. Sie orchestriert,
entscheidet und committet; Routinearbeit geht an die Projekt-Agenten.

| Schritt | Skill | Hier gilt |
|---|---|---|
| Fachliches klären | `superpowers:brainstorming` | Mit dem Maintainer auf Deutsch. Entwurf nach `docs/superpowers/specs/JJJJ-MM-TT-<thema>-design.md`, Freigabe abwarten. |
| Planen | `superpowers:writing-plans` | Plan nach `docs/superpowers/plans/`. Global Constraints übernehmen die Regeln unten. |
| Umsetzen | `superpowers:subagent-driven-development` | Projekt-Agenten als Sub-Agenten (Tabelle unten). Ledger im Workspace von `sdd-workspace` unter `.superpowers/sdd/<plan>/` (nicht versioniert). Auf dem Branch der Sitzung, kein eigener Worktree. |
| Fehler suchen | `superpowers:systematic-debugging` | Ursache vor Fix, auch bei roter CI. |
| Fertigstellen | `superpowers:finishing-a-development-branch` | Ohne Options-Menü immer „PR“: Draft-PR gegen `main` (in der Cloud per `gh api repos/…/pulls -F draft=true`). Merge und Release entscheidet der Maintainer. |

**Freigaben:** Fachliche Anforderungen werden pro Feature geplant und freigegeben; danach freie Hand bei der
Umsetzung. Rückfragen nur bei Auswirkungen auf den Betrieb (Homecloud, Datenbank, Mail), nicht umkehrbaren Schritten
(Merge, Release, Löschen, Force-Push auf fremde Branches) und fachlichen Lücken, die sichtbares Verhalten, Rechte oder
Datenschutz ändern. Alles andere entscheidet Claude selbst, wie es der Skill verlangt: während der Umsetzung als
Ruling im Ledger, dauerhafte technische Entscheidungen als ADR. Kleine Änderungen außerhalb eines Plans macht die
Hauptsitzung direkt; dafür lohnt kein Agent.

**Vorrangregeln gegenüber den Skill-Vorlagen:**

- **Sub-Agenten committen und pushen nie**, auch wenn eine Vorlage „commit your work“ sagt. Die Hauptsitzung
  committet jede Aufgabe direkt nach dem Bericht des Implementers (vor dem Review, damit `review-package` mit
  `BASE..HEAD` arbeitet). Fix-Runden sind nur vorübergehend eigene Commits (`git commit --fixup`), damit die
  Nachprüfung einen klaren Diff hat; sobald die Aufgabe abgenommen ist, werden sie in den Aufgaben-Commit gesquasht
  (`git rebase -i --autosquash`).
- **Möglichst wenige Commits:** Ein PR enthält so wenige Commits wie sinnvoll – ein Commit je fachlich
  zusammengehörendem Teil, keine eigenen Fix- oder Review-Commits. Auch Korrekturen nach der Gesamtprüfung oder aus
  dem PR-Review werden in den passenden Commit gesquasht. Umschreiben nur auf dem eigenen Branch, Push mit
  `--force-with-lease`.
- **Dispatch:** `subagent_type` ist der Name des Projekt-Agents (statt `general-purpose`), das Modell wird immer
  ausdrücklich per `model` mitgegeben.
- **Modelle:** Die Kopfzeile eines Agents ist der Standard. Opus für Rechte, Sicherheit, Datenschutz, Integration über
  mehrere Apps und die Gesamtprüfung; Sonnet sonst; Haiku nur für `ci-triage` und sehr kleine Nachprüfungen.
- **Prüfbasis:** die Diff-Datei aus `review-package` für den Bereich, den die Hauptsitzung vorgibt. Für die
  Gesamtprüfung `git merge-base origin/main HEAD` bis `HEAD`.
- **Fix-Loop:** Funde behebt der Implementer der Aufgabe (fortgesetzt), danach eine Nachprüfung, höchstens fünf Runden
  wie im Skill. Nur einzeilige, offensichtliche Korrekturen macht die Hauptsitzung selbst und lässt sie mitprüfen.
- **Keine verschachtelten Sub-Agenten:** Agents rufen keine weiteren Agents auf.
- **Fertig heißt:** Die Hauptsitzung führt die Prüfkette (Befehle unten) vor dem Draft-PR selbst einmal aus; alles
  grün, bei Oberflächenänderungen E2E grün und Hilfe angepasst, Gesamtprüfung ohne offene Critical/Important. Dann
  Draft-PR ohne Nachfrage erstellen, PR beobachten und rote CI selbst beheben (`ci-triage`, dann
  `superpowers:systematic-debugging`).
- **Offene Kleinigkeiten** aus Reviews landen gesammelt in der PR-Beschreibung, nicht im Nichts.

## Projekt-Agenten

| Agent | Standardmodell | Wofür |
|---|---|---|
| `implementer` | Sonnet | eine Aufgabe aus dem Plan umsetzen, test-first, Bericht in Datei |
| `reviewer` | Sonnet | Aufgaben-Review, Nachprüfung, Gesamtprüfung – nur lesend |
| `docs-writer` | Sonnet | Hilfe-Kapitel, ADRs, Architektur, Betrieb, `django.po` |
| `e2e-runner` | Sonnet | Portal im Container starten, Playwright mit axe, Referenzbilder und Hilfe-Screenshots auf Auftrag |
| `ci-triage` | Haiku | rote CI auslesen: Check, Schritt, entscheidende Logzeilen |

Ein Auftrag an einen Agent enthält: Pfad zum Aufgaben-Brief, Pfad der Berichtsdatei, Entscheidungen aus früheren
Aufgaben (Schnittstellen, Rulings), was ausdrücklich nicht zu tun ist. Breite Suchen im Code macht der eingebaute
Agent `Explore`.

## Befehle

```bash
uv sync && npm ci && npm run vendor          # vendor baut auch das CSS; beim Arbeiten an Templates: npm run watch
PORTAL_DEBUG=true uv run python manage.py runserver
uv run ruff format . && uv run ruff check --fix . && PORTAL_SECRET_KEY=ci uv run mypy portal && uv run pytest
PORTAL_SECRET_KEY=ci uv run python manage.py makemigrations --check --dry-run
uv run python scripts/check_neutral.py          # keine Vereins- oder Sportart-Bezüge
uv run python manage.py makemigrations          # nach Modelländerungen, Migration mit committen
PORTAL_DEBUG=true uv run python manage.py seed_demo   # Demodaten „TSV Musterstadt“ (nur Entwicklung, E2E)
```

E2E (Docker nötig): `e2e/README.md`. Ablauf: frischer Container mit `PORTAL_TEST_MAIL_DIR`, Einrichtung mit dem Code aus
`manage.py setup_code` (Projekt `einrichtung`), dann `seed_demo --force`, dann alle übrigen Projekte. `seed_demo` setzt
eine Einrichtung voraus (ein Vereinsadministrator darf existieren).

**In der Cloud-Umgebung von Claude Code:**

- GitHub nur über `gh api` (REST): PRs `repos/…/pulls`, CI `repos/…/commits/<sha>/check-runs`, Logs
  `repos/…/actions/jobs/<id>/logs`. `gh pr`, `gh run` und GraphQL gehen nicht.
- Docker zuerst starten: `pgrep dockerd || (nohup dockerd > /tmp/dockerd.log 2>&1 &)`.
- Das Image lässt sich hier nur mit einem Umweg bauen (`ghcr.io` gesperrt, Proxy-CA im Build unbekannt); wie, steht in
  `.claude/agents/e2e-runner.md`. Das Dockerfile im Repo bleibt unverändert.

## Apps

`portal.core` (Rahmen, Menü, Backup, Zeitplaner, Änderungsprotokoll, technische Verwaltung), `portal.club` (Verein,
Abteilungen, Branding), `portal.people` (Personen, Rollen, Felder, Rechte, CSV-Import, „Meine Daten“, Demodaten),
`portal.accounts` (Benutzer 1:1 zur Person, Einladungen, allauth), `portal.events` (Veranstaltungen, Termine,
Zielgruppen, Teilnahme, Übungsleiter und Stunden, Ferien und Feiertage), `portal.notifications` (Push-Benachrichtigungen,
Mail als Ersatz), `portal.billing` (Stundensätze, Abrechnungen, Freigabe, PDF/CSV), `portal.compliance` (Vorlagen,
Erklärungen, Nachweise, Einwilligungen), `portal.shop` (Produkte, Bestellrunden, Bestellungen), `portal.membership` (Mitgliedsanträge, Austritt, Tarife, SEPA-Mandate), `portal.privacy` (Auskunft, Löschen, Fristen, Volljährigkeit), `portal.help`
(Hilfe). Mehr in `docs/ARCHITECTURE.md`.

## Vereinsneutralität

Code, Templates, Tests, Doku und Hilfetexte nennen weder einen Verein noch eine Sportart. Beispiel- und Testdaten
nutzen den fiktiven „TSV Musterstadt“ mit den Abteilungen „Leichtathletik“ und „Turnen“. Vereinsinhalte (Name,
Logo, Farben, Kontakt) stehen im Portal (Modell `Club`), nie im Code. `scripts/check_neutral.py` prüft das in der CI.

## Sprache und Begriffe

- Doku, Kommentare, Oberflächentexte, Commits und PRs auf Deutsch (Oberfläche in Du-Form); Code-Bezeichner englisch.
- **„Benutzer“** (Code: `user`) für alle, die sich anmelden können – nicht „Konto“. **„Person“** für Vereinsdaten.
- Rollen: „Vereinsmitglied“, „Abteilungsmitglied“, „Übungsleiter“, „Abteilungsleiter“, „Abteilungsadministrator“,
  „Vereinsleiter“, „Vereinsadministrator“, „Vertreter“, „Gast“.
- **„Push-Benachrichtigung“** – nie „Push“ allein oder „Push-Nachricht“; im Code `push_notification`.
- **„Übungsleiter“** für alle, die an einem Termin eine Rolle wie Trainer oder Betreuer haben – nie „Team“ (Code: `team`).
- Passkeys heißen „Passkey“. Texte von allauth und anderen Paketen passen wir über
  `portal/locale/de/LC_MESSAGES/django.po` an; danach `uv run pybabel compile -d portal/locale -D django` und die
  `.mo` mit committen.

## Regeln

- **Commits:** Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:` …). `feat` = Minor,
  `fix` = Patch, `!`/`BREAKING CHANGE` = Major. Die CI prüft das, das Release entsteht daraus automatisch.
- **Kompatibilität:** keine Breaking Changes und keine Major-Version ohne ausdrückliche Freigabe.
- **Module:** neue Fachbereiche als eigene App unter `portal/<bereich>/`. Fachlogik in `services.py`, Views schlank.
  Querverweise zwischen Apps nur über Services/Modelle, nicht über Views.
- **Rechte:** nur auf dem Server über `portal/people/rights.py`, jede Prüfung mit Bezug (Verein oder Abteilung X). Kein
  Zugriff → 404 bei Objekten außerhalb der Sicht, 403 bei sichtbaren Objekten ohne Änderungsrecht. Anzeige in Templates
  spiegelt das. Nur der Verein legt Personen an und pflegt Mitgliedschaften, Abteilungen laden ein und vergeben ihre
  Rollen; niemand ändert eigene Rollen (ADR 0004). Administratoren geben nie frei (ADR 0006).
- **Veranstaltungen:** Sichtbarkeit von Terminen nur über `portal/events/visibility.py`, Zielgruppen nur über
  `targeting.py`, Teilnahme und Rechte am Termin über `registration.py`, `participants.py` und `trainers.py`,
  Veranstalter-Rechte in `rights.py`. Keine Teilnahme an Veranstaltungen fremder Abteilungen. Benachrichtigungen hängen
  über `portal/events/hooks.py` (nach dem Commit) an. Begriffe: „Funktion“ (nie „Rolle am Termin“), „Termin“,
  „Veranstalter“, „Stunden bestätigen“, „Tagesplan“, „Ferien und Feiertage“, „Favorit“ (ADR 0008–0012).
  Gäste (Personen mit der Rolle Gast, ohne Benutzer) nur über `guests.py` anlegen, ändern und löschen, Mails an Gäste
  nur über `guest_mail.py`. Ein Schnellzugang gibt keine Rechte; das Kalender-Abo wird bei jedem Abruf geprüft.
  Begriffe: „Gast“, „Anmeldelink“, „Gast-Seite“, „Schnellzugang“, „Kalender-Abo“ (ADR 0013, 0014).
- **Abrechnung:** Sätze, Einreichen, Freigabe und Sperre nur über `portal/billing/services.py`, `rates.py` und
  `rights.py`. Freigaben nur durch Leiter über `people.rights.can_approve`, nie durch Administratoren. Anbindung an
  `events` nur über Registrierungen; `events` importiert `billing` nie. Zeilen sind Schnappschüsse. Begriffe:
  „Abrechnung“, „Stundensatz“, „Einreichen“, „Freigeben“, „Zurückgeben“, „Zurückziehen“, „Korrigierte Abrechnung“,
  „Frist“, „Freibetrag“, „Meine Abrechnung“ (ADR 0015).
- **Erklärungen, Nachweise und Einwilligungen:** Vorlagen und Versionen nur über `portal/compliance/catalog.py`,
  Antworten nur über die Services in `portal/compliance/` (`declarations.py`, `proofs.py`, `consents.py`), Rechte über
  `rights.py`. Beantwortete Versionen bleiben unverändert, kein Text wird kopiert. Prüfen nur Leiter, nie
  Administratoren (wie `people.rights.can_approve`). Das Führungszeugnis ist nie eine Datei, nur ein Vermerk. Hinweise
  statt Sperren. Bei Einwilligungen ist der jüngste gültige Eintrag der Stand; ein Widerruf ist immer möglich; auf
  Papier erfassen Leiter und Administratoren; am Termin sind sie nicht sichtbar. Anbindung an `events`, `billing` und
  `people` nur über Registrierungen; keine bestehende App importiert `compliance`. Begriffe: „Vorlage“, „Version“,
  „Erklärung“ (abgeben), „Nachweis“ (einreichen, prüfen, annehmen, ablehnen, gültig bis), „Einwilligung“
  (einwilligen, ablehnen, widerrufen, „auf Papier erfasst“), „Führungszeugnis“ (Vermerk, eingesehen),
  „Übungsleiterpauschale“, „Meine Nachweise“, „Vier-Augen-Prinzip“, „Hinweise“, „Erinnerungen“ (ADR 0016, 0017).
- **Shop:** Produkte, Bestellrunden und Einstellungen nur über `portal/shop/catalog.py`, Bestellungen, Bestätigen und
  Haken nur über `portal/shop/services.py`, Rechte über `rights.py`. Verwaltet wird mit den Rechten der
  Veranstaltungen, auch eigene Bestellungen; das Bestätigen ist keine Freigabe. Positionen sind Schnappschüsse,
  Bestellnummern werden nie neu vergeben, die Haken haben zwischen Bestellen und Bezahlen keine Reihenfolge. Keine
  App außer `privacy` importiert `shop`. Begriffe: „Shop“, „Produkt“, „Variante“, „Partner-Shop“, „Bestellrunde“,
  „Sammelbestellung“, „Einzelbestellung“, „Bestellung“, „Position“, „vorläufiger Betrag“, „Betrag bestätigen“,
  „Zahlungsinformationen“, „bezahlt“, „beim Partner-Shop bestellt“, „geliefert“, „verschickt“, „ausgegeben“,
  „stornieren“, „Meine Bestellungen“ (ADR 0021).
- **Mitgliedschaft:** Anträge nur über `portal/membership/services.py`, Austritt und Kündigungsregeln über
  `resignation.py`, Tarife über `tariffs.py`, Mandate über `mandates.py`, Rechte über `rights.py`. Personen und
  Mitgliedschaften nur über `people.services`. Entscheiden, Austritte, Tarife, Kündigungsregeln, SEPA, volle IBAN und
  Export nur Vereinsleiter; Vereinsadministratoren sehen, entscheiden aber nie; über eigene Sachen entscheidet ein anderer
  (ADR 0006). Für Minderjährige (bekanntes Geburtsdatum unter 18) handeln nur Vertreter. Austritt wirkt ohne Freigabe.
  Kontoinhaber und IBAN nur verschlüsselt über `portal.core.crypto`, nie in Mails, Benachrichtigungen, Protokoll oder
  Technik; volle IBAN nur über `mandates.reveal` und den Export, beides protokolliert. Mandatsreferenzen werden nie neu
  vergeben. Keine App außer `privacy` importiert `membership`. Begriffe: „Mitgliedsantrag“, „Mitglied werden“,
  „Annehmen“, „Ablehnen“, „Austritt erklären“, „Kündigungsregeln“, „Tarif“, „Vereinstarif“, „Abteilungstarif“,
  „SEPA-Mandat“, „Mandatsreferenz“, „Gläubiger-ID“, „Kontoinhaber“, „Tarif prüfen“, „Mitgliedsanträge annehmen“,
  „Alter für Tarife“ („Jahrgang“, „Geburtsdatum“) (ADR 0022).
- **Datenschutz:** Wer personenbezogene Daten ändert, protokolliert das mit `portal.core.audit.log` (bei Feldern mit
  `snapshot`/`diff`). `AuditEntry` bezieht sich über `person_id`/`user_id` (Integer, kein Fremdschlüssel). Auskunft und
  Löschen nur über `portal/privacy/` (`export.py`, `deletion.py`, `lifecycle.py`, `rights.py`); die technische
  Verwaltung löscht keine Personen. Neue Daten zu Personen oder Benutzern in die Auskunft aufnehmen und beim Löschen
  mitnehmen; neue Gründe zum Behalten in `lifecycle.py`, Löschsperren über `holds.register_hold`. Keine bestehende App
  importiert `privacy`. Begriffe: „Auskunft“, „Person löschen“, „Löschung vorgemerkt“, „Grund für die Speicherung“
  (ADR 0018).
- **Technische Verwaltung:** jedes neue Modell in der `admin.py` seiner App registrieren, abgeleitet von
  `portal.core.admin.PortalAdmin`; Tokens und Schlüssel als `secret_fields`. Änderungen mit fachlicher Wirkung (Rollen,
  Staff-Rechte, Löschen) laufen auch dort über die Services.
- **Benachrichtigungen:** Tägliches nur über `portal.notifications.services.notify` bzw. `notify_person` (Push-Benachrichtigung,
  sonst Mail; Empfänger über `people.services.recipients`). Einladung, Anmeldecode, Sicherheit des Zugangs und neue
  Verknüpfungen immer direkt per Mail.
- **Anmeldung:** django-allauth; Passkey, Passwort und Mail-Code sind gleichwertig. Keine Selbstregistrierung, Zugänge nur
  per Einladung.
- **Wiederkehrende Jobs** über `portal.core.scheduler.register_periodic` bzw. `register_daily`.
- **Oberfläche:** Tailwind CSS mit DaisyUI. DaisyUI-Komponenten so verwenden, wie sie dokumentiert sind; Tailwind-Klassen
  für Layout. Farben nur über die DaisyUI-Farbrollen der Themes `portal-light`/`portal-dark` in
  `portal/assets/app.css`, beide prüfen. Nach neuen Klassen `npm run css`. Seiten erweitern `layouts/page.html`:
  einheitlicher Seitenkopf, eine Hauptaktion (am Handy unten in der `.action-bar`), alles Weitere und Löschen im Menü
  „Weitere Aktionen“. Warnungen und Fehler als `alert alert-soft alert-error`, Status-Badges `badge-soft badge-error`
  bzw. `badge-ghost`; Hinweise und Badges nie in Gelb oder Gold. Bedien-Icons aus Bootstrap Icons. Keine Inline-Skripte
  oder -Styles (CSP); JavaScript als Datei unter `portal/static/js/`. Keine externen CDNs oder Schriften.
  Navigation nach Bereichen (ADR 0020): „Ich“ (mit Familie), Abteilung (nur bei eigenem Amt), „Verein“. In der
  Oberfläche kein Sammelbegriff („Bereich“, „Profil“, „Modus“); Hilfe und Doku sagen „Bereich“. Neue
  Verwaltungsseiten tragen das Veranstalter-Segment (bzw. `assign_area`), nutzen `area_scoped`/`area_url` und melden
  ihren Menüpunkt über `register_menu` in `<app>/menu.py`. Aufgaben für „Zu tun“ meldet eine App über
  `portal.core.todo.register`, Kennzahlen der Übersichten über `portal.core.overview` (in `ready()`); nur, was jemand
  tun muss. Wer Rechte einer App ändert, zieht Menü und den Paritätstest `test_menu_matches_app_rights` nach.
- **Hilfe:** Ändert sich eine in der Hilfe beschriebene Seite oder ein Ablauf sichtbar, im selben PR das Kapitel in
  `portal/help/templates/help/chapters/` anpassen (Oberflächentexte wörtlich aus den Templates) und die Screenshots mit
  `npm run help:screenshots` neu erzeugen. Neue Bereiche bekommen ein Kapitel (`portal/help/chapters.py`).
- **Barrierefreiheit:** WCAG AA; neue Seiten in `e2e/pages.spec.ts` mit axe prüfen.
- **Tests:** test-first. pytest für Fachlogik und Rechte (`portal/<app>/tests/`), E2E für wichtige Abläufe. Keine Tests
  überspringen oder abschwächen, um grün zu werden. Testausgabe ohne Warnungen aus dem eigenen Code.
- **Datenbank:** SQLite; Änderungen nur über Django-Migrationen. Lange Schreibtransaktionen vermeiden.
- **Konfiguration:** Betrieb nur über `PORTAL_*`-Umgebungsvariablen (`portal/settings.py`, `docs/betrieb.md`);
  Vereinsinhalte nur im Portal. Mail-Versand (unter „Verein“ → „E-Mail-Versand“) und der erste Vereinsadministrator
  (Einrichtungsseite mit Code aus dem Log) sind Vereinseinstellungen im Portal, keine Variablen (ADR 0007).
  Geheimschlüssel und VAPID-Schlüssel erzeugt das Portal selbst (Datei `secret_key` im Datenverzeichnis bzw.
  Datenbank); die Variablen sind optional und haben Vorrang (ADR 0019).
- **Abhängigkeiten:** Python in `pyproject.toml`/`uv.lock`, Frontend-Bibliotheken in `package.json`
  (kopiert bzw. gebaut von `npm run vendor`). Renovate hält alles aktuell.
- **Produktion:** Es gibt noch keinen Stack. Er kommt später als eigener Schritt mit Freigabe des Maintainers ins Repo
  `tlandsberger/homecloud` (`application/sport-club-portal/`); neue Umgebungsvariablen müssen dort nachgezogen werden
  (`docs/betrieb.md`).
