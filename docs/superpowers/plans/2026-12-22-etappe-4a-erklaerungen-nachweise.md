# Etappe 4a – Erklärungen und Nachweise Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Übungsleiter geben Erklärungen ab und reichen Nachweise ein, Leiter prüfen, das Portal erinnert und löscht
nach Frist. Einwilligungen folgen in 4b.

**Architecture:** Neue App `portal.compliance` mit gemeinsamen Vorlagen und nummerierten Versionen; Antworten als
`Declaration` und `Proof` (4b ergänzt `Consent`). Anbindung an `events`, `billing` und `people` nur über Registrierungen;
keine bestehende App importiert `compliance`.

**Tech Stack:** Django 6.1, SQLite, Tailwind/DaisyUI, htmx, pytest, Playwright+axe.

**Spec:** `docs/superpowers/specs/2026-12-22-etappe-4-erklaerungen-nachweise-einwilligungen-design.md` (bindend;
4a umfasst 5.1–5.3, 5.5–5.7 ohne Einwilligungen).

## Global Constraints

- Alles aus `CLAUDE.md` (Rechte serverseitig, 404 außerhalb der Sicht / 403 sichtbar ohne Recht, Audit mit
  `person_id`, `PortalAdmin` (Antworten nur lesend), CSP, DaisyUI, `layouts/page.html`, Hilfe im selben PR, axe,
  test-first, keine Warnungen, Vereinsneutralität, keine Herkunftsbezüge, Du-Form).
- Vorlage: Veranstalter (Abteilung oder Verein = `department` leer), Art `declaration`/`consent`/`proof` (4a baut
  `declaration` und `proof`; `consent` im Modell vorgesehen, in der Oberfläche erst 4b), Name, aktiv, Zielgruppe,
  Erinnerungsvorlauf in Tagen; Erklärung: Turnus `once`/`yearly`; Nachweis: Gültigkeit in Monaten oder leer =
  unbefristet, Anhang ja/nein, Vier-Augen-Prinzip ja/nein; Merkmal `police_certificate` (nur Nachweis, nie Anhang, nur
  Vereinsvorlage) oder `trainer_allowance` (nur Erklärung `yearly`); höchstens eine aktive Vorlage je Merkmal und
  Veranstalter.
- Versionen fortlaufend je Vorlage ab 1; mit Antwort unveränderlich und nicht löschbar; „Inhalt geändert“ entscheidet,
  ob neu geantwortet werden muss (Erklärungen; Nachweise behalten ihre Prüfung). Kein Text wird in Antworten kopiert.
- Pflege der Vorlagen: Leiter und Administratoren des Veranstalters; Vereinsvorlagen Vereinsleiter und
  Vereinsadministrator. Keine mitgelieferten Vorlagen.
- Übungsleiter (Spec 5.2): Rolle Übungsleiter beim Veranstalter (Verein: bei irgendeinem) oder Funktion an nicht
  abgesagtem Termin dieses Veranstalters in den letzten 12 Monaten oder fest eingeteilt in laufendem Zeitplan.
- Antworten durch die Person (volljährig mit eigenem Benutzer) oder ihre Vertreter (sonst), wie
  `people.services.recipients`.
- Prüfen nur Leiter (Vereinsvorlage: Vereinsleiter oder Abteilungsleiter einer Abteilung, in der die Person
  Übungsleiter ist; Abteilungsvorlage: Abteilungsleiter der Abteilung und Vereinsleiter); Administratoren nie; eigene
  bzw. vertretene Person nur nach der Regel von `people.rights.can_approve`; Vier-Augen: zwei verschiedene Prüfer.
- Führungszeugnis: nur Vermerk (eingesehen am, ausgestellt am, kein einschlägiger Eintrag), nie Anhang; höchstens ein
  bestätigter Vermerk je Person; „nicht bestätigen“ ohne Grund, Meldung gelöscht, fester Text an die Person.
- Anhänge PDF/JPG/PNG bis 10 MB unter `uploads/nachweise/`, nur über Views mit Rechteprüfung (Muster
  `events/attachments.py`).
- Hinweise statt Sperren; beim Einteilen nur für Leiter/Administratoren des Veranstalters, beim Einreichen nur für
  Person/Vertreter.
- Aufbewahrung: Pauschale 10 Jahre nach Ende des Bezugsjahres; andere Erklärungen 3 Jahre nach Tätigkeitsende bzw.
  Ablösung; Nachweise 3 Jahre nach Ablauf bzw. (unbefristet/ungeprüft) nach Tätigkeitsende; Führungszeugnis-Vermerk
  3 Monate nach Tätigkeitsende. Tätigkeitsende = letzter Tag als Übungsleiter insgesamt (täglicher Job hält es fest).
- Benachrichtigungen über `notify`/`notify_person`; Bestätigung einer Erklärung direkt per Mail
  (`notifications.services.send_mail`).
- Antworten CASCADE an der Person, Versionen PROTECT an der Vorlage.
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Neue Version mit „Inhalt geändert“ während eine Erklärung schon abgegeben ist:** Die Person ist wieder „offen“,
   die alte Abgabe bleibt bestehen und verweist auf ihre Version – Task 3 (`test_new_content_version_reopens`).
2. **Jahreswechsel bei „je Kalenderjahr“:** Abgabe am 31.12. zählt für dieses Jahr, am 01.01. ist die Person für das
   neue Jahr offen (Ortszeit) – Task 3 (`test_yearly_declaration_by_local_year`).
3. **Vier-Augen-Prinzip mit nur einem Leiter:** Annahme bleibt bei „1 von 2 Prüfungen“; dieselbe Person kann nicht
   zweimal prüfen; Hinweis „Es braucht eine zweite Person.“ – Task 4 (`test_four_eyes_needs_second_person`).
4. **Übungsleiter verliert Rolle und hat keine Termine mehr:** nach 12 Monaten ohne Funktion nicht mehr betroffen,
   Tätigkeitsende = letzter Tag; Führungszeugnis-Vermerk nach weiteren 3 Monaten gelöscht – Tasks 2 und 6
   (`test_activity_end_after_role_removed`, `test_police_note_deleted_three_months_after_end`).
5. **Anhang mit falscher Endung oder zu groß, oder Führungszeugnis mit Datei:** abgelehnt mit Meldung, nichts
   gespeichert – Task 4 (`test_proof_upload_rules`, `test_police_certificate_rejects_attachment`).

---

### Task 1: App, Vorlagen und Versionen

**Files:**
- Create: `portal/compliance/{__init__,apps,models,catalog,rights,admin,urls,views,forms}.py`, Templates `compliance/templates/compliance/{template_list,template_form,version_form}.html`,
  Migration `0001_initial.py`, Tests `tests/{conftest,test_catalog}.py`
- Modify: `portal/settings.py` (App nach `portal.billing`), `portal/urls.py`, `portal/core/navigation.py`,
  `portal/core/audit.py` (`Area.COMPLIANCE`)

**Interfaces:**
- Produces:
  - `models.Kind` (`DECLARATION`, `CONSENT`, `PROOF`), `models.Feature` (`POLICE_CERTIFICATE`, `TRAINER_ALLOWANCE`, leer),
    `models.Cycle` (`ONCE`, `YEARLY`), `models.Audience` (`TRAINERS`, `CLUB_MEMBERS`, `DEPARTMENT_MEMBERS`, `GUESTS`).
  - `models.Template(department→Department null PROTECT, kind, name, is_active, audience: JSONField list, feature,
    cycle, validity_months: int|None, allows_attachment, four_eyes, reminder_days=30, created_at)`.
  - `models.TemplateVersion(template→Template PROTECT, number, text, content_changed: bool, created_at, created_by)`;
    `UniqueConstraint(template, number)`.
  - `catalog.create_template(department, data, by) -> Template`, `catalog.update_template(template, data, by)`,
    `catalog.add_version(template, text, content_changed, by) -> TemplateVersion`,
    `catalog.edit_version(version, text, by)` (nur ohne Antwort), `catalog.delete_version(version, by)` (nur ohne
    Antwort), `catalog.current_version(template) -> TemplateVersion | None`, `catalog.CatalogError`.
  - `rights.can_manage_templates(user, department) -> bool`.
  - `catalog.register_usage(func: Callable[[TemplateVersion], bool])` (Antworten melden sich in Task 3/4 an).
  - URLs `vorlagen/<scope>/` (`compliance_templates`), `…/neu/`, `vorlagen/eintrag/<pk>/`, `…/version/`.

- [ ] **Step 1: Tests:** `test_manage_rights` (Abteilungsleiter und -administrator Turnen ja für Turnen, nein für
  Leichtathletik (404); Vereinsleiter/Vereinsadministrator für Verein; Übungsleiter nein (404 außerhalb, 403 wenn
  sichtbar)); `test_version_numbers_continue` (Versionen 1, 2, 3; die unbenutzte 3 löschen; nächste Version
  bekommt 4 – Nummern werden nie wiederverwendet); `test_version_locked_after_answer` (über `register_usage`-Stub: bearbeiten/löschen ⇒
  `CatalogError`); `test_feature_rules` (Führungszeugnis nur Nachweis, nur Verein, kein Anhang; Pauschale nur Erklärung
  jährlich; zweite aktive Vorlage mit gleichem Merkmal und Veranstalter ⇒ Fehler); `test_audience_rules` (Erklärung und
  Nachweis nur `TRAINERS`; Vereinsmitglieder nur bei Vereinsvorlagen); `test_template_changes_audited`;
  `test_no_shipped_templates` (nach Migration 0 Vorlagen).
- [ ] **Step 2:** FAIL-Lauf.
- [ ] **Step 3:** Umsetzen; Seite „Vorlagen“ je Veranstalter (Liste mit Art, Version, aktiv), Formular, „Neue Version“
  mit Häkchen „Inhalt geändert – alle müssen neu antworten“. Einwilligungs-Art ist im Formular in 4a nicht wählbar.
- [ ] **Step 4:** Prüfkette grün (ruff, mypy, pytest, makemigrations --check, check_neutral, npm run css).
- [ ] **Step 5:** Commit `feat: Vorlagen für Erklärungen und Nachweise`.

### Task 2: Betroffene, Tätigkeitsende und Stand

**Files:**
- Create: `portal/compliance/audience.py`, `portal/compliance/status.py`, Tests `test_audience.py`, `test_status.py`
- Modify: `models.py` (+ `TrainerActivity`), `apps.py` (Tagesjob), Migration

**Interfaces:**
- Consumes: Task 1; `events.visibility.trainer_roles()`, `events.models.Participation/Occurrence/ScheduleTrainer`.
- Produces:
  - `models.TrainerActivity(person 1:1 CASCADE, last_active_on: date)`.
  - `audience.trainer_ids(department: Department | None, today: date) -> set[int]` (Spec 5.2, feste Zahl Abfragen;
    `department=None` = bei irgendeinem Veranstalter).
  - `audience.persons_for(template, today) -> set[int]` (4a: nur `TRAINERS`).
  - `audience.record_activity(today=None) -> None` (Tagesjob: setzt `last_active_on = today` für alle aktuellen
    Übungsleiter insgesamt).
  - `audience.activity_end(person_id) -> date | None` (None = noch aktiv).
  - `status.State` (`OPEN`, `PENDING`, `EXPIRING`, `VALID`, `REJECTED`), `status.Entry(template, person, state,
    valid_until, answer)`; `status.for_person(person, today=None) -> list[Entry]`;
    `status.for_template(template, today=None) -> list[Entry]` (feste Zahl Abfragen).
- [ ] **Step 1: Tests:** `test_trainer_by_role`, `test_trainer_by_function_last_12_months` (Termin vor 12 Monaten +1 Tag
  ⇒ nein; abgesagter Termin ⇒ nein), `test_trainer_by_fixed_schedule`, `test_club_template_any_organizer`,
  `test_activity_end_after_role_removed`, `test_status_query_count` (2 vs. 20 Personen gleich). Status-Tests mit
  Stub-Antworten folgen in Task 3/4.
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Betroffene und Stand für Erklärungen und Nachweise`.

### Task 3: Erklärungen und „Meine Nachweise“

**Files:**
- Create: `portal/compliance/declarations.py`, Templates `my_records.html` (+ Partials), Tests `test_declarations.py`,
  `test_my_records.py`
- Modify: `models.py` (+ `Declaration`), `status.py`, `views.py`, `urls.py`, `core/navigation.py` („Meine Nachweise“,
  Icon `bi-patch-check`, für Übungsleiter und Vertreter von Übungsleitern), Migration

**Interfaces:**
- Consumes: Tasks 1–2; `people.services.recipients`, `visibility.own_persons`, `people.services.is_adult`,
  `billing.services.year_total` **nicht** importieren – Freibetrag über eine Registrierung `compliance.declarations.
  register_allowance(func: Callable[[Person, int], tuple[Decimal, Decimal] | None])`, billing meldet sich an.
- Produces:
  - `models.Channel` (`PORTAL`, `PAPER`, `GUEST_PAGE`).
  - `models.Declaration(person CASCADE, version→TemplateVersion PROTECT, year: int|None, given_at, given_by→User
    SET_NULL, given_by_name, channel, recorded_by_name)`; eindeutig je (person, template über version, year).
  - `declarations.can_answer(user, person) -> bool` (Person volljährig mit eigenem Benutzer ⇒ nur sie; sonst Vertreter);
    `declarations.give(person, template, by, today=None) -> Declaration`; `declarations.record_paper(person, template,
    by, given_on) -> Declaration` (Leiter); `declarations.delete(declaration, by)` (Leiter, Audit).
  - URLs `nachweise/` (`compliance_my_records`), `nachweise/erklaerung/<template>/<person>/` (GET Text, POST abgeben).
- [ ] **Step 1: Tests:** `test_give_once_and_yearly`, `test_yearly_declaration_by_local_year`,
  `test_new_content_version_reopens`, `test_text_change_keeps_answer` (Version ohne „Inhalt geändert“ ⇒ bleibt gültig),
  `test_who_may_answer` (Volljährige mit Benutzer selbst, Vertreter nicht; Minderjährige: Vertreter; Leiter 403, Fremde
  404), `test_confirmation_mail_sent` (direkt per Mail an Person bzw. Vertreter), `test_allowance_shown`
  (Pauschale zeigt „Bisher abgerechnet 225,00 € von 3.000,00 €“, ohne Freibetrag keine Zeile), `test_paper_and_delete_by_leader`,
  `test_declarations_audited`, `test_my_records_lists_own_and_represented`, `test_version_usage_registered`
  (Version mit Abgabe gesperrt).
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Erklärungen abgeben`.

### Task 4: Nachweise, Führungszeugnis und Prüfung

**Files:**
- Create: `portal/compliance/proofs.py`, Templates `proof_form.html`, `review_list.html`, `proof_detail.html`, Tests
  `test_proofs.py`, `test_police_certificate.py`, `test_review.py`
- Modify: `models.py` (+ `Proof`, `ProofReview`), `rights.py`, `status.py`, `views.py`, `urls.py`, `core/navigation.py`
  („Nachweise prüfen“ für Prüfer), `apps.py` (Signal: Datei löschen), Migration

**Interfaces:**
- Consumes: Tasks 1–3; `people.rights.can_approve`, `is_self_approval`.
- Produces:
  - `models.ProofStatus` (`SUBMITTED`, `ACCEPTED`, `REJECTED`); `models.Proof(person CASCADE, version PROTECT,
    issued_on, valid_until: date|None, attachment FileField null, filename, status, submitted_at, submitted_by_name,
    reject_reason, police_seen_on: date|None)`; `models.ProofReview(proof CASCADE, reviewer→User SET_NULL,
    reviewer_name, reviewed_at, self_review: bool)`.
  - `rights.reviewers_for(template, person) -> QuerySet[User]`; `rights.can_review(user, proof) -> bool`.
  - `proofs.submit(person, template, issued_on, upload, by) -> Proof`; `proofs.record(person, template, issued_on,
    upload, by) -> Proof` (Prüfer; zählt als erste Prüfung); `proofs.accept(proof, by, seen_on=None)`;
    `proofs.reject(proof, by, reason)`; `proofs.police_decline(proof, by)`; `proofs.response(proof) -> HttpResponse`.
  - URLs `nachweise/nachweis/<template>/<person>/`, `nachweise/pruefen/` (`compliance_review`),
    `nachweise/eintrag/<pk>/`, `…/datei/`, `…/annehmen/`, `…/ablehnen/`.
- [ ] **Step 1: Tests:** `test_proof_upload_rules` (Endungen PDF/JPG/PNG, 10 MB Grenze inklusive, sonst Fehler, nichts
  gespeichert), `test_valid_until` (ausgestellt 15.03.2026, 24 Monate ⇒ 15.03.2028; unbefristet ⇒ None),
  `test_who_reviews` (Vereinsvorlage: Vereinsleiter ja, Abteilungsleiter einer Abteilung, in der die Person Übungsleiter
  ist, ja, anderer Abteilungsleiter nein; Abteilungsvorlage: Abteilungsleiter und Vereinsleiter; Administratoren nie),
  `test_self_review_rule` (eigene/vertretene Person nur mit `allows_self_approval`), `test_four_eyes_needs_second_person`,
  `test_direct_record_counts_as_first_review`, `test_reject_requires_reason`,
  `test_police_certificate_rejects_attachment`, `test_police_note_single_and_replaces`,
  `test_police_decline_stores_no_reason` (Meldung gelöscht, Audit ohne Text, Mail/Nachricht mit festem Text),
  `test_attachment_access` (Person, Vertreter, Prüfer ja; Administrator 404; `nosniff`, Content-Type aus Endung),
  `test_file_removed_with_proof`, `test_review_list_query_count`, `test_status_states` (offen, eingereicht, läuft ab im
  Vorlauf, gültig, abgelaufen ⇒ offen, abgelehnt).
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Nachweise einreichen und prüfen`.

### Task 5: Übersicht, Hinweise und Erinnerungen

**Files:**
- Create: `portal/compliance/notices.py`, `portal/compliance/hints.py`, Template `overview.html`, Tests
  `test_overview.py`, `test_hints.py`, `test_notices.py`
- Modify: `portal/events/trainers.py` (neu `register_assign_hint(func: Callable[[Person, Event], list[str]])`, Ausgabe
  im Einteilen-Bereich nur für Leiter/Administratoren), `portal/billing/services.py` (neu `register_submit_hint(func:
  Callable[[Person, Department | None], list[str]])`, Anzeige auf „Meine Abrechnung“ beim Monat), `apps.py`, `views.py`,
  `urls.py`, `core/navigation.py`

**Interfaces:**
- Consumes: Tasks 2–4.
- Produces: `hints.missing(person, department) -> list[str]` (Namen fehlender/abgelaufener Vorlagen des Veranstalters
  und vereinsweit); Übersicht `nachweise/uebersicht/<scope>/` (`compliance_overview`) für Leiter und Administratoren:
  Vorlagen mit Zahlen, je Vorlage Personen mit Stand (Administratoren nur lesend); Jobs:
  `notices.daily(now=None)` (9–20 Uhr, Schlüssel `compliance-open-<template>-<person>-<JJJJ-MM>`,
  `compliance-expiring-<proof>-<valid_until>`, `compliance-version-<version>-<person>`), `notices.weekly(now=None)`
  (Montag, an Prüfer: offene Prüfungen und fehlende Nachweise ihres Bereichs, Schlüssel
  `compliance-weekly-<user>-<JJJJ-WW>`).
- [ ] **Step 1: Tests:** `test_overview_rights_and_counts`, `test_overview_query_count`,
  `test_assign_hint_only_for_managers` (Leiter sieht „Es fehlt: Führungszeugnis“, mitleitender Übungsleiter sieht nichts),
  `test_submit_hint_for_person_only`, `test_daily_reminders_once`, `test_expiring_reminder_uses_lead_days`,
  `test_weekly_summary_monday_only`, `test_no_hint_without_active_templates`.
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Übersicht, Hinweise und Erinnerungen zu Nachweisen`.

### Task 6: Aufbewahrung und Auskunft

**Files:**
- Create: `portal/compliance/retention.py`, Tests `test_retention.py`, `test_export.py`
- Modify: `apps.py` (`register_daily`, `register_export` „Erklärungen und Nachweise“)

**Interfaces:**
- Consumes: Tasks 2–4 (`activity_end`), `events.services.register_export`.
- Produces: `retention.run(today=None) -> dict[str, int]` (Zahl gelöschter Einträge je Art, Audit ohne Inhalte).
- [ ] **Step 1: Tests:** `test_allowance_kept_ten_years` (Bezugsjahr 2026 ⇒ löschen ab 01.01.2037),
  `test_other_declarations_three_years_after_end_or_replacement`, `test_expired_proof_three_years`,
  `test_unlimited_proof_after_activity_end`, `test_police_note_deleted_three_months_after_end`,
  `test_active_again_keeps_police_note`, `test_attachment_file_deleted`, `test_export_person_lists_records`
  (ohne Anhangsinhalt, ohne Ablehnungsgrund beim Führungszeugnis).
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Aufbewahrung von Erklärungen und Nachweisen`.

### Task 7: Demodaten, E2E, Hilfe und Doku

**Files:**
- Create/Modify: `portal/compliance/demo.py` (Phase nach den Abrechnungen: Vereinsvorlagen „Ehrenkodex“ (Erklärung
  einmalig), „Erweitertes Führungszeugnis“ (Merkmal, 60 Monate, Vier-Augen), Abteilungsvorlage „Erste-Hilfe-Kurs“
  (Nachweis, 24 Monate, Anhang) mit Platzhaltertexten; eine abgegebene Erklärung, ein eingereichter und ein
  angenommener Nachweis, ein bestätigter Führungszeugnis-Vermerk), `portal/people/tests/test_seed_demo.py`,
  `e2e/nachweise.spec.ts` (Vorlage anlegen, Erklärung abgeben, Nachweis mit Anhang einreichen, prüfen, Führungszeugnis
  bestätigen), `e2e/pages.spec.ts` (alle neuen Seiten mit axe), Hilfe: neues Kapitel `nachweise.html` in
  `portal/help/chapters.py`, Anpassung `uebungsleiter.html`, `verein.html`, `abteilungen.html`; Screenshots;
  `docs/adr/0016-erklaerungen-und-nachweise.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md` (App `portal.compliance`, Regel
  „Erklärungen und Nachweise“, Begriffe)
- [ ] **Step 1:** Demodaten und Seed-Test.
- [ ] **Step 2:** E2E über `e2e-runner`; Referenzbilder bei gewollten Änderungen neu.
- [ ] **Step 3:** `docs-writer`: Hilfe, ADR, Architektur, CLAUDE.md-Vorschlag (Hauptsitzung übernimmt).
- [ ] **Step 4:** `npm run help:screenshots`, ganze Prüfkette.
- [ ] **Step 5:** Commit `docs: Hilfe, ADR und Demodaten für Erklärungen und Nachweise`.

### Abschluss

- [ ] Prüfkette aus CLAUDE.md, E2E grün, Gesamtprüfung (Opus) ohne offene Critical/Important.
- [ ] Draft-PR „Etappe 4a – Erklärungen und Nachweise“ gegen `main`.
