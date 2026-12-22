# Etappe 3 – Übungsleiterabrechnung Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Übungsleiter rechnen bestätigte Stunden je Monat und Veranstalter ab; Leiter prüfen, geben frei oder zurück;
PDF und CSV als Ablage.

**Architecture:** Neue App `portal.billing` (Sätze, Abrechnungen, Freigabe, PDF, CSV, Benachrichtigungen). Sie dockt an
`portal.events` nur über Registrierungen an (`locks.register_lock`, neu `trainers.register_function_check`) und nutzt
`people.rights.can_approve` für Freigaben. `events` importiert `billing` nie.

**Tech Stack:** Django 6.1, SQLite, fpdf2 (schon Abhängigkeit), Tailwind/DaisyUI, htmx, pytest, Playwright+axe.

**Spec:** `docs/superpowers/specs/2026-12-22-etappe-3-uebungsleiterabrechnung-design.md` (bindend), dazu Gesamtentwurf
`docs/superpowers/specs/2026-12-20-vereinsportal-design.md` Abschnitte 6.2, 9, 9.1.

## Global Constraints

- Alles aus `CLAUDE.md` (Rechte nur serverseitig, 404 außerhalb der Sicht / 403 sichtbar ohne Recht, Audit mit
  `person_id`, `PortalAdmin`, CSP, DaisyUI, `layouts/page.html` mit einer Hauptaktion und „Weitere Aktionen“, Hilfe im
  selben PR, axe, test-first, keine Warnungen aus eigenem Code, Vereinsneutralität, keine Herkunftsbezüge, Deutsch in
  Du-Form, „Funktion“ statt „Rolle am Termin“).
- Satz je **Person, Funktion (`EventFunction`, gehört zum Veranstalter), „gültig ab“**; Betrag `Decimal(7,2)` > 0; es
  gilt der jüngste Satz mit `valid_from <= Termintag`; nur abrechnungsrelevante Funktionen (`is_billable`). Kein
  Grundsatz.
- Sätze pflegen nur **Abteilungsleiter** (eigene Abteilung) und **Vereinsleiter** (alle); Administratoren nie. Eigener
  Satz bzw. Satz einer vertretenen Person nur mit `allows_self_approval` an der eigenen Rolle Abteilungsleiter dieser
  Abteilung (Audit-Vermerk „eigener Satz“); Vereinsleiter nie für den eigenen.
- **Funktion nur mit Satz:** übernehmen nur mit Satz am Termintag; bei Zeitplänen und neuen Veranstaltungen: heute.
  Gilt auch beim Erzeugen von Terminen aus festen Einteilungen. Bestehende Einteilungen bleiben.
- **Eine Abrechnung je Person, Monat, Veranstalter** (Abteilung oder Verein = `department` leer). Monat nach lokalem
  Datum (`Europe/Berlin`) von `Occurrence.starts_at`.
- Offener Monat = berechnet aus Teilnahmen mit abrechnungsrelevanter Funktion, Status angemeldet, Stunden bestätigt.
- Einreichen ab dem 1. des Folgemonats durch die Person oder ihren Vertreter; Voraussetzungen: ≥ 1 bestätigte Zeile,
  jede Zeile mit Satz am Termintag, keine unbestätigten vergangenen Einsätze in diesem Monat bei diesem Veranstalter.
- Schnappschuss je Zeile: Beginn, Ende, Veranstaltung, Funktion, Minuten, Satz, Betrag. Betrag je Zeile =
  `minutes / 60 * rate`, `ROUND_HALF_UP` auf 0,01 €; Summen sind Summen der Zeilen.
- **Sperre:** eingereicht oder freigegeben ⇒ der ganze Monat der Person beim Veranstalter: keine Änderung an
  Funktion, Zeit, Stunden, Bestätigung; kein neues Einteilen/Übertragen/Bestätigen mit abrechnungsrelevanter Funktion.
  Text: „Die Abrechnung für diesen Monat ist eingereicht. Zum Nachtragen muss sie zurückgegeben werden.“
- **Frist:** Vereinseinstellung Tag (1–28) + Folgemonate (1–12), leer = keine Frist; Beispiel Tag 5, 3 Monate:
  Januar → 5. April. Verspätet entsteht beim ersten Einreichen und bleibt.
- **Status:** eingereicht → freigegeben | zurückgegeben (Rückmeldung Pflicht) → erneut eingereicht. Freigegebene lassen
  sich mit Rückmeldung zurückgeben (Rückfrage-Modal); danach „Korrigierte Abrechnung – ersetzt die Freigabe vom
  TT.MM.JJJJ“.
- **Freigabe** nur über `people.rights.can_approve(user, claim.department, claim.person)`; Vermerk „eigene Freigabe“,
  wenn `people.rights.is_self_approval`. Kann niemand freigeben: „Für diese Abrechnung gibt es niemanden, der freigeben
  darf.“ und Warnung unter „Verein“.
- PDF wie Gesamtentwurf 9.1 (Hochformat A4, „Tätigkeitsnachweis Übungsleiter“, Spalten Einsätze
  `Datum · Zeit · Veranstaltung · Funktion`, keine Stundenspalte, keine Unterschriftsfelder, Kopf und Übersicht nur
  Seite 1, Tabellenkopf wiederholt, Fuß „Erstellt TT.MM.JJJJ · Seite X von Y“ + Kontakt-Mail des Vereins).
- CSV: Semikolon, UTF-8 mit BOM, Formelschutz wie `portal/events/export.py`.
- **Freibetrag:** Vereinseinstellung (Betrag, leer = keine Anzeige): „Bisher abgerechnet X € von Y €“ = Summe
  eingereichter und freigegebener Abrechnungen der Person im Kalenderjahr über alle Veranstalter.
- Benachrichtigungen nur über `notifications.services.notify`/`notify_person` mit eindeutigem `key` je Anlass.
- Fremdschlüssel von Abrechnung und Satz auf Person `PROTECT`; Auskunft (`export_person`) um „Abrechnungen“ und
  „Stundensätze“ erweitert.
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Satzwechsel mitten im Monat** (Satz ab dem 15.): Zeilen vor und nach dem 15. bekommen je ihren Satz; die
   Übersicht hat eine Zeile je Funktion und Satz – Task 2 (Test `test_rate_change_mid_month_two_overview_rows`).
2. **Termin am Monatswechsel** (31.12., 23:30–00:30 Ortszeit): zählt zum Dezember, nicht zum Januar (UTC) – Task 2
   (Test `test_month_by_local_start`).
3. **Einsätze bei zwei Veranstaltern im selben Monat:** zwei getrennte Abrechnungen; Einreichen der einen sperrt die
   andere nicht – Task 2 (Test `test_two_organizers_two_claims_separate_locks`).
4. **Gleichzeitiges Einreichen** (Person und Vertreter, zwei Tabs): genau eine Abrechnung, der zweite Versuch bekommt
   „Die Abrechnung ist schon eingereicht.“ statt eines Fehlers 500 – Task 2 (Test `test_submit_twice_one_claim`).
5. **Abteilungsleiter vertritt einen minderjährigen Übungsleiter:** Freigabe nur mit `allows_self_approval`, sonst
   403; Satz für ihn ebenso – Tasks 1 und 3 (Tests `test_rate_for_represented_person_needs_self_approval`,
   `test_approve_claim_of_represented_person`).

---

### Task 1: App, Stundensätze und „Funktion nur mit Satz“

**Files:**
- Create: `portal/billing/{__init__,apps,models,rates,rights,admin,urls,views,forms}.py`,
  `portal/billing/templates/billing/rates.html`, `portal/billing/migrations/0001_initial.py`,
  `portal/billing/tests/{__init__,conftest,test_rates,test_function_check}.py`
- Modify: `portal/settings.py` (App nach `portal.events`), `portal/urls.py`, `portal/events/trainers.py`,
  `portal/events/schedules.py` (nur falls nötig), `portal/core/navigation.py` („Stundensätze“ für Leiter),
  `portal/events/services.py` (`export_person`-Registrierung oder Erweiterung, s. u.)

**Interfaces:**
- Produces:
  - `billing.models.HourlyRate(person→Person PROTECT, function→EventFunction PROTECT, valid_from: date,
    amount: Decimal(7,2), created_at, created_by→User SET_NULL)`; `UniqueConstraint(person, function, valid_from)`.
  - `billing.rates.rate_for(person_id: int, function_id: int, day: date) -> HourlyRate | None`
  - `billing.rates.rates_for(person_ids, function_ids, until: date) -> dict[tuple[int, int], list[HourlyRate]]`
    (eine Abfrage, je Schlüssel nach `valid_from` absteigend; für Monate und Prüfansicht)
  - `billing.rates.add_rate(person, function, valid_from, amount, by) -> HourlyRate`,
    `billing.rates.delete_rate(rate, by) -> None` (lehnt ab, wenn eine `ClaimLine` den Satz nutzt – ab Task 2 über
    `ClaimLine.rate_ref`; in Task 1 genügt die Prüfung als Funktion `rate_in_use(rate) -> bool`, die ab Task 2
    befüllt wird)
  - `billing.rights.can_manage_rates(user, department: Department | None) -> bool` (Leiter; `department=None` nur
    Vereinsleiter); `billing.rights.can_edit_rate(user, department, person) -> bool` (inkl. eigener Satz);
    `billing.rights.rate_editors_exist(department, person) -> bool` (für den Hinweis)
  - `events.trainers.register_function_check(check: Callable[[Person, EventFunction, Event, date], str | None])`;
    `function_unavailable(person, function, event, day: date | None = None)` fragt alle Prüfungen ab (`day` leer ⇒
    heute); `available_schedule_trainers(schedule)` wendet sie mit heute an.
  - URL `stundensaetze/<scope>/` (`organizers.scope_of`/`parse_scope`), Name `billing_rates`.

- [ ] **Step 1: Tests schreiben** (`test_rates.py`, `test_function_check.py`):
  `test_rate_for_latest_valid_from` (Sätze ab 01.01. 15,00 und ab 15.03. 18,00 → 14.03. ⇒ 15,00, 15.03. ⇒ 18,00,
  31.12. Vorjahr ⇒ None); `test_rate_only_for_billable_function` (`add_rate` auf nicht abrechnungsrelevante Funktion ⇒
  `BillingError`); `test_amount_must_be_positive`; `test_only_leaders_manage_rates` (Abteilungsleiter Turnen ja für
  Turnen, nein für Leichtathletik; Vereinsleiter ja; Abteilungs- und Vereinsadministrator nein; Seite: 404 für
  Admins der anderen Abteilung, 403 für Admins der eigenen); `test_own_rate_needs_self_approval` (ohne Einstellung ⇒
  nein, mit ⇒ ja und Audit-Text enthält „eigener Satz“; Vereinsleiter für sich ⇒ nein);
  `test_rate_for_represented_person_needs_self_approval`; `test_rate_page_hint_when_nobody_can_edit` (einziger
  Abteilungsleiter ohne Einstellung ist selbst Übungsleiter, kein Vereinsleiter ⇒ Hinweis bei der Person);
  `test_rate_change_audited_with_person_id`; `test_function_without_rate_not_offered` (abrechnungsrelevante Funktion
  ohne Satz ⇒ `function_unavailable` meldet Text mit „Stundensätze“, nicht abrechnungsrelevante unberührt);
  `test_function_check_uses_occurrence_day` (Satz ab morgen ⇒ heutiger Termin nein, Termin übermorgen ja);
  `test_schedule_generation_skips_trainer_without_rate` (feste Einteilung ohne Satz ⇒ neue Termine ohne ihn, mit
  `trainer_missing_since`); `test_existing_assignment_stays_after_rate_deleted`; `test_export_person_lists_rates`.
- [ ] **Step 2:** `uv run pytest portal/billing -q -o addopts=""` ⇒ FAIL (Modul fehlt).
- [ ] **Step 3:** Umsetzen. Seite „Stundensätze“: je Übungsleiter (Personen mit Rolle Übungsleiter beim Veranstalter
  plus Personen mit Satz) und abrechnungsrelevanter Funktion heute gültiger Satz, künftiger Satz, Verlauf; Formular
  „Satz hinzufügen“ (Person, Funktion, gültig ab, Betrag); Löschen mit Rückfrage (POST). Admin: `HourlyRate` nur lesend.
  Registrierung der Prüfung in `BillingConfig.ready()`. `export_person`: Erweiterung über eine Registrierung, falls
  `events.services.export_person` keine kennt, eine einfache `register_export(name, func)` in `events/services.py`
  anlegen (Name „Stundensätze“).
- [ ] **Step 4:** ganze Suite, ruff, mypy, `makemigrations --check`, `check_neutral`, `npm run css` grün.
- [ ] **Step 5:** Commit `feat: Stundensätze und Funktion nur mit Satz`.

### Task 2: Monate, Einreichen, Sperre, Frist und „Meine Abrechnung“

**Files:**
- Create: `portal/billing/services.py`, `portal/billing/templates/billing/my_claims.html` (+ Partials),
  `portal/billing/tests/{test_months,test_submit,test_lock,test_my_claims}.py`, Migration
- Modify: `portal/billing/models.py`, `portal/club/models.py` + Migration, `portal/club/forms.py`
  (`ClubGeneralForm`), Template „Verein → Allgemein“, `portal/events/views.py` (`my_hours` ⇒ Weiterleitung auf
  `my_claims`; Bestätigen/Zurücknehmen leiten auf `my_claims`), `portal/events/notices.py` (Links auf `my_claims`),
  `portal/core/navigation.py` („Meine Abrechnung“ statt „Meine Stunden“)

**Interfaces:**
- Consumes: Task 1 (`rates_for`, `rate_for`), `events.trainers.open_confirmations(user)`, `trainers.confirm/unconfirm`,
  `events.locks.register_lock`, `visibility.own_persons(user)`.
- Produces:
  - `Club.billing_deadline_day: PositiveSmallIntegerField(null)`, `Club.billing_deadline_months:
    PositiveSmallIntegerField(null)`, `Club.tax_free_allowance: DecimalField(9,2, null)`.
  - `billing.models.ClaimStatus` (`SUBMITTED="submitted"` „eingereicht“, `APPROVED="approved"` „freigegeben“,
    `RETURNED="returned"` „zurückgegeben“).
  - `billing.models.Claim(person PROTECT, department→Department PROTECT null, month: date (1. des Monats), status,
    submitted_at, submitted_by→User SET_NULL, submitted_by_name, submitted_as ("self"|"representative"), is_late,
    decided_at, decided_by→User SET_NULL, decided_by_name, self_approved, feedback, corrected_from: date|None,
    total_minutes, total_amount: Decimal(9,2))`; Eindeutigkeit über zwei bedingte `UniqueConstraint`s
    (`department` gesetzt / leer).
  - `billing.models.ClaimLine(claim CASCADE, participation→Participation PROTECT, rate_ref→HourlyRate PROTECT,
    starts_at, ends_at, event_title, function_name, minutes, rate: Decimal(7,2), amount: Decimal(9,2))`.
  - `billing.services.month_of(occurrence) -> date`; `deadline(month: date) -> date | None`;
    `MonthLine`, `OverviewRow(function_name, rate, minutes, amount)`, `MonthView(person, department, month, lines,
    overview, total_minutes, total_amount, claim: Claim | None, missing_rates: list[str], unconfirmed: list,
    deadline, can_submit: bool, reason: str)`;
    `months_for(person, today: date | None = None) -> list[MonthView]` (offene und eingereichte, neueste zuerst);
    `submit(person, department, month, by, today=None) -> Claim` (raises `BillingError`);
    `year_total(person, year: int) -> Decimal`; `lock_reason(participation) -> str | None`.
  - URLs: `abrechnung/` (`my_claims`), `abrechnung/einreichen/` (POST: `person`, `scope`, `monat=JJJJ-MM`).

- [ ] **Step 1: Tests schreiben:** `test_month_by_local_start`; `test_open_month_from_confirmed_billable_only`
  (unbestätigt, nicht abrechnungsrelevant, abgemeldet, PENDING fehlen); `test_rate_change_mid_month_two_overview_rows`;
  `test_amount_rounding_half_up` (50 Min × 12,35 € = 10,29 €; 20 Min × 10,00 € = 3,33 €);
  `test_submit_snapshot_survives_changes` (nach Einreichen Satz, Funktionsname, Veranstaltungstitel ändern ⇒ Zeilen
  unverändert); `test_submit_requires_next_month` (im laufenden Monat ⇒ `BillingError`); `test_submit_requires_rates`
  (Fehlertext nennt Funktion und Datum); `test_submit_requires_all_confirmed`; `test_submit_by_representative_marks_it`
  (`submitted_as="representative"`); `test_submit_by_others_forbidden` (Leiter ⇒ 403, Fremde ⇒ 404);
  `test_submit_twice_one_claim`; `test_two_organizers_two_claims_separate_locks`;
  `test_lock_blocks_changes_and_new_assignment` (eingereicht ⇒ `confirm`, `unconfirm`, `set_function` mit
  abrechnungsrelevanter Funktion am Termin desselben Monats lehnen mit dem Sperrtext ab; Teilnehmer ohne Funktion
  unberührt; zurückgegeben ⇒ wieder möglich); `test_deadline_setting` (Tag 5, 3 ⇒ Januar → 5. April; leer ⇒ None;
  Formular lehnt Tag 29 und Monate 13 ab); `test_late_marked_on_first_submit_and_kept`;
  `test_year_total_and_allowance_display` (Freibetrag 3000 ⇒ „Bisher abgerechnet 225,00 € von 3.000,00 €“; leer ⇒
  keine Anzeige; zählt eingereicht und freigegeben über zwei Veranstalter, nicht zurückgegeben);
  `test_my_claims_lists_own_and_represented`; `test_old_hours_url_redirects`; `test_export_person_lists_claims`.
- [ ] **Step 2:** FAIL-Lauf.
- [ ] **Step 3:** Umsetzen. `submit` in einer kurzen Transaktion; `IntegrityError` ⇒ `BillingError("Die Abrechnung ist
  schon eingereicht.")`; erneutes Einreichen einer zurückgegebenen Abrechnung ersetzt ihre Zeilen. Sperre über
  `register_lock`: greift für Teilnahmen mit abrechnungsrelevanter Funktion, deren Person/Veranstalter/Monat eine
  eingereichte oder freigegebene Abrechnung hat (auch ungespeicherte Teilnahmen). Seite „Meine Abrechnung“ gemäß
  Spec 5.5 (oben „Noch bestätigen“ mit den bisherigen Formularen von „Meine Stunden“, darunter Monate je Person und
  Veranstalter mit Status-Badges `badge-ghost` bzw. `badge-soft badge-error` für zurückgegeben/verspätet). Audit
  `claim_submit`.
- [ ] **Step 4:** Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Abrechnungen einreichen`.

### Task 3: Freigabe, Prüfansicht und Korrektur

**Files:**
- Create: `portal/billing/review.py`, Templates `billing/claims.html` (Monate je Veranstalter), `billing/review.html`,
  `billing/claim_detail.html`, Tests `test_approve.py`, `test_review.py`
- Modify: `services.py`, `rights.py`, `views.py`, `urls.py`, `portal/core/navigation.py` („Abrechnungen“),
  Verein-Übersicht (Warnung), `portal/club/` Template der Vereinsseite

**Interfaces:**
- Consumes: Task 2 (`Claim`, `ClaimStatus`, `months_for`), `people.rights.can_approve`, `is_self_approval`.
- Produces:
  - `billing.rights.can_view_claim(user, claim) -> bool` (Person, Vertreter, wer freigeben darf);
    `can_decide(user, claim) -> bool`; `deciders(claim) -> list[User]` (aktive Benutzer, für die `can_decide` gilt);
    `can_review(user, department) -> bool` (Leiter des Veranstalters bzw. Vereinsleiter).
  - `billing.services.approve(claim, by) -> None`; `send_back(claim, by, feedback: str) -> None` (auch für
    freigegebene: setzt `corrected_from` auf das Datum der Freigabe); `undecidable_count() -> int`.
  - `billing.review.review(department, month) -> list[ReviewGroup(occurrence, lines: list[ReviewLine], flags:
    set[str])]` mit Flags `"cancelled"`, `"too_long"`, `"duplicate_function"`, `"different_minutes"` (Übungsleiter
    rechnen am selben Termin unterschiedliche Minuten ab).
  - URLs: `abrechnungen/<scope>/` (`billing_claims`), `abrechnungen/<scope>/<JJJJ-MM>/` (`billing_review`),
    `abrechnungen/eintrag/<pk>/` (`billing_claim`), `.../freigeben/`, `.../zurueckgeben/` (POST).

- [ ] **Step 1: Tests:** `test_who_may_approve` (Abteilungsleiter des Veranstalters ja, anderer Abteilung nein (404),
  Vereinsleiter ja, Abteilungs- und Vereinsadministratoren sehen Abrechnungen nicht (404), Vereinsveranstaltung nur
  Vereinsleiter; die Person selbst sieht ihre Abrechnung, Freigeben ⇒ 403); `test_self_approval_flag` (mit Einstellung ⇒
  `self_approved=True`, Audit „eigene Freigabe“; ohne ⇒ 403); `test_approve_claim_of_represented_person`;
  `test_send_back_requires_feedback`; `test_resubmit_after_return`; `test_reopen_approved_marks_correction`
  (freigegeben am 05.12. ⇒ zurückgeben ⇒ erneut einreichen ⇒ freigeben ⇒ `corrected_from == 2026-12-05`);
  `test_reopen_needs_confirmation_without_js` (GET auf zurückgeben bei freigegebener zeigt Rückfrage-Seite, ändert
  nichts); `test_nobody_can_approve_hint_and_club_warning`; `test_review_groups_and_flags` (abgesagter Termin,
  130 Minuten bei 90-Minuten-Termin, zwei Übungsleiter mit derselben Funktion, zwei Übungsleiter am selben Termin mit
  90 und 60 Minuten ⇒ `different_minutes`; gleiche Minuten ⇒ kein Flag); `test_review_query_count` (feste Grenze
  bei 20 Zeilen); `test_decisions_audited`.
- [ ] **Step 2:** FAIL-Lauf.
- [ ] **Step 3:** Umsetzen; `decided_by_name` und `submitted_by_name` als Schnappschuss des Namens. Rückfrage vor dem
  Zurückgeben einer freigegebenen Abrechnung als DaisyUI-Modal mit Server-Fallback.
- [ ] **Step 4:** Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Abrechnungen freigeben und zurückgeben`.

### Task 4: PDF und CSV

**Files:**
- Create: `portal/billing/pdf.py`, `portal/billing/export.py`, Tests `test_pdf.py`, `test_csv.py`
- Modify: `views.py`, `urls.py`, Templates (Knöpfe)

**Interfaces:**
- Consumes: Task 3 (`can_view_claim`, `can_review`), `club.branding` (Logo-Datei des Veranstalters, PNG),
  `Club.contact_email`.
- Produces: `billing.pdf.claim_pdf(claim) -> bytes`, Dateiname `abrechnung-<JJJJ-MM>-<nachname>-<vorname>.pdf`
  (slugify); `billing.export.claims_csv(department, month) -> str`; `billing.export.all_claims_csv(month) -> str`
  (Vereinsleiter); URLs `abrechnungen/eintrag/<pk>/pdf/`, `abrechnungen/<scope>/<JJJJ-MM>/csv/`,
  `abrechnungen/alle/<JJJJ-MM>/csv/`.

- [ ] **Step 1: Tests:** `test_pdf_only_for_approved` (sonst 404); `test_pdf_access` (Person, Vertreter, Freigebende
  ja; Administrator 404); `test_pdf_contents` (Text per `pypdf` falls vorhanden, sonst über die Zeichenketten im
  unkomprimierten Inhalt bei `compress=False` im Test: „Tätigkeitsnachweis Übungsleiter“, Monat „November 2026“,
  Mitgliedsnummer, „eigene Freigabe“ bei Vermerk, „verspätet eingereicht“, „Korrigierte Abrechnung – ersetzt die
  Freigabe vom 05.12.2026“, Spalten „Datum“, „Zeit“, „Veranstaltung“, „Funktion“, kein „Std.“ in der Einsatztabelle,
  „Seite 1 von“); `test_pdf_umlauts_and_euro` (kein Fehler bei „Jürgen Öztürk“, „€“); `test_pdf_many_lines_pages`
  (60 Einsätze ⇒ ≥ 2 Seiten); `test_csv_columns_and_bom`; `test_csv_formula_guard` (Name „=SUMME(1)“ ⇒ `'=SUMME(1)`);
  `test_csv_only_approved_and_rights`; `test_downloads_audited`.
- [ ] **Step 2:** FAIL-Lauf.
- [ ] **Step 3:** Umsetzen mit `fpdf2` (eingebaute Helvetica, Text in Windows-1252 kodierbar machen), Layout nach
  Gesamtentwurf 9.1.
- [ ] **Step 4:** Prüfkette grün.
- [ ] **Step 5:** Commit `feat: PDF und CSV für Abrechnungen`.

### Task 5: Benachrichtigungen

**Files:**
- Create: `portal/billing/notices.py`, `portal/billing/tests/test_notices.py`
- Modify: `services.py` (Hooks nach dem Commit), `apps.py` (Jobs)

**Interfaces:**
- Consumes: `notifications.services.notify`, `notify_person`, `people.services.recipients`, `rights.deciders`,
  `core.scheduler.register_periodic`.
- Produces: Schlüssel `billing-submitted-<claim>-<submitted_at.timestamp>`, `billing-decided-<claim>-<decided_at>`,
  `billing-reminder-<person>-<JJJJ-MM>`, `billing-deadline-<person>-<scope>-<JJJJ-MM>`.

- [ ] **Step 1: Tests:** `test_submit_notifies_deciders_not_self`; `test_decision_notifies_person_or_representatives`;
  `test_monthly_reminder_once` (1. des Monats ab 9 Uhr, nur Personen mit bestätigten Stunden im Vormonat ohne
  Abrechnung; zweimal ausführen ⇒ eine Nachricht); `test_deadline_reminder_only_with_deadline`;
  `test_notices_after_commit` (bei Rollback keine Nachricht).
- [ ] **Step 2:** FAIL-Lauf.
- [ ] **Step 3:** Umsetzen über `transaction.on_commit`; Job über `register_periodic` (idempotent über Schlüssel).
- [ ] **Step 4:** Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Benachrichtigungen zur Abrechnung`.

### Task 6: Demodaten, E2E, Hilfe und Doku

**Files:**
- Modify/Create: `portal/billing/demo.py` (über die Demodaten-Registrierung in `people/demo.py`: Sätze für die
  Demo-Übungsleiter, ein eingereichter und ein freigegebener Vormonat), `portal/people/tests/test_seed_demo.py`,
  `e2e/abrechnung.spec.ts` (Satz anlegen; Stunden bestätigen; einreichen; als Leiter prüfen, zurückgeben, erneut
  einreichen, freigeben; PDF und CSV herunterladen), `e2e/pages.spec.ts` (alle neuen Seiten mit axe), Hilfe: neues
  Kapitel `abrechnung.html` in `portal/help/chapters.py` (Übungsleiter und Leiter), Anpassung `uebungsleiter.html`
  („Meine Abrechnung“ statt „Meine Stunden“), `verein.html` (Frist, Freibetrag, Warnung), Screenshots,
  `docs/adr/0015-uebungsleiterabrechnung.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md` (App `portal.billing`, Regel
  „Abrechnung“, Begriffe)
- [ ] **Step 1:** Demodaten und Seed-Test.
- [ ] **Step 2:** E2E über `e2e-runner`; Referenzbilder bei gewollten Änderungen neu.
- [ ] **Step 3:** `docs-writer`: Hilfe, ADR, Architektur, CLAUDE.md-Vorschlag (Hauptsitzung übernimmt).
- [ ] **Step 4:** `npm run help:screenshots`, ganze Prüfkette.
- [ ] **Step 5:** Commit `docs: Hilfe, ADR und Demodaten für die Abrechnung`.

### Abschluss

- [ ] Prüfkette aus CLAUDE.md, E2E grün, Gesamtprüfung (Opus) ohne offene Critical/Important.
- [ ] Draft-PR „Etappe 3 – Übungsleiterabrechnung“ gegen `main`.
