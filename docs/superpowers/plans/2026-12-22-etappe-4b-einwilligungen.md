# Etappe 4b – Einwilligungen Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Personen bzw. ihre Vertreter erteilen oder widerrufen Einwilligungen nach Vorlagen; Leiter sehen den Stand
und erfassen Papier; Gäste willigen über die Gast-Seite ein.

**Architecture:** Erweiterung von `portal.compliance` (4a): Vorlagen der Art `consent` in der Oberfläche freigeben,
neue Antwortart `ConsentRecord` (Ereignisliste, jüngster Eintrag = Stand), Zielgruppen über Mitglieder und Gäste
hinaus, Anbindung an „Meine Daten“ (`people`) und Gast-Seite (`events`) nur über neue Registrierungen.

**Tech Stack:** Django 6.1, SQLite, Tailwind/DaisyUI, pytest, Playwright+axe.

**Spec:** `docs/superpowers/specs/2026-12-22-etappe-4-erklaerungen-nachweise-einwilligungen-design.md` (bindend;
4b = 5.1 Art Einwilligung, 5.2 Zielgruppen, 5.4, 5.6 „Einwilligungen“, 5.7 Einwilligungen).

## Global Constraints

- Alles aus `CLAUDE.md` (insbesondere Regel „Erklärungen und Nachweise“: Vorlagen über `catalog.py`, Antworten über
  Services in `portal/compliance/`, Anbindung nur über Registrierungen, keine bestehende App importiert `compliance`;
  Rechte serverseitig, 404/403, Audit mit `person_id`, `PortalAdmin` (Antworten nur lesend, Löschen nur per Kaskade),
  CSP, DaisyUI, Hilfe im selben PR, axe, test-first, Vereinsneutralität, keine Herkunftsbezüge, Du-Form).
- Einwilligungen sind nicht auf Fotos beschränkt; der Zweck steht im Text der Vorlage. **Am Termin und in der
  Teilnehmerliste sind Einwilligungen nicht sichtbar.**
- Zielgruppe einer Einwilligungs-Vorlage (Mehrfachauswahl): Übungsleiter, Vereinsmitglieder (nur Vereinsvorlage,
  aktive Vereinsmitgliedschaft), Abteilungsmitglieder (aktiver Zeitraum; Verein: in irgendeiner Abteilung), Gäste
  (Rolle Gast beim Veranstalter; Verein: bei irgendeinem). Deaktivierte Abteilungen zählen nicht.
- Je Vorgang ein Eintrag: Person, Version, Ja/Nein, Zeitpunkt, Benutzer (Name als Schnappschuss), Weg (`portal`,
  `guest_page`, `paper` mit Name der erfassenden Person), bei Gast-Seite für Minderjährige Name der
  erziehungsberechtigten Person. Jüngster Eintrag = Stand; Widerruf = neuer Eintrag „Nein“, gilt sofort. Kein Text wird
  kopiert.
- Ohne Eintrag oder nach einer neueren Version mit „Inhalt geändert“: offen („nicht eingewilligt“).
- Wer antwortet: wie `declarations.answerers` (eigener aktiver Benutzer und nicht bekannt minderjährig ⇒ die Person
  selbst; sonst Vertreter). Gäste über die Gast-Seite: volljährig per Klick, minderjährig (oder ohne Geburtsdatum) nur
  mit Name der erziehungsberechtigten Person.
- Papier: Leiter und Administratoren des Veranstalters (Vereinsvorlage: Vereinsleiter und Vereinsadministrator; dazu
  Abteilungsleiter und -administratoren für ihre Personen, analog Übersicht 4a/R14).
- Einsehen: Person und Antwortberechtigte unter „Meine Daten“ → „Einwilligungen“; Leiter und Administratoren in der
  Übersicht je Vorlage (nur lesend außer Papier).
- Volljährigkeit: Einwilligungen der Vertreter gelten weiter; am 18. Geburtstag Hinweis „Prüfe deine Einwilligungen“
  an die Person (wenn sie einen Benutzer hat), danach antwortet sie selbst.
- Aufbewahrung: abgelöste und widerrufene Einträge 3 Jahre nach Widerruf bzw. Ablösung löschen; der jüngste Eintrag
  bleibt, solange die Person existiert. Einwilligungen binden Gäste nicht (Gast-Löschjob löscht sie mit).
- Erinnerungen höchstens 60 Tage Vorlauf bzw. „Neue Fassung“ nur für Versionen jünger als 60 Tage (wie 4a/R17).
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Widerruf und erneute Einwilligung:** Ja → Nein → Ja ergibt drei Einträge, Stand „eingewilligt“; die
   Aufbewahrung löscht nur die beiden älteren nach 3 Jahren – Tasks 1 und 5 (`test_history_and_current_state`,
   `test_retention_keeps_latest`).
2. **Kind wird 18, Vertreter versucht zu widerrufen:** ab dem Geburtstag (Ortszeit) 403, die Person selbst darf; die
   Einwilligung der Eltern gilt weiter – Task 2 (`test_answerer_switches_on_18th_birthday`).
3. **Minderjähriger Gast ohne Namen der erziehungsberechtigten Person:** Fehlermeldung, kein Eintrag – Task 3
   (`test_guest_minor_requires_guardian_name`).
4. **Person in zwei Abteilungen, Vereinsvorlage für Abteilungsmitglieder:** genau eine Zeile in jeder Übersicht, ein
   Stand – Task 4 (`test_club_consent_listed_once_per_person`).
5. **Neue Version ohne „Inhalt geändert“:** bisherige Einwilligung gilt weiter; mit „Inhalt geändert“: offen, Nein und
   Ja der alten Version zählen nicht mehr – Task 1 (`test_content_change_reopens_consent`).

---

### Task 1: Einwilligungs-Vorlagen, Einträge und Stand

**Files:**
- Create: `portal/compliance/consents.py`, Tests `tests/test_consents.py`
- Modify: `models.py` (+ `ConsentRecord`, `Channel.GUEST_PAGE` falls fehlt), `catalog.py` (Art `consent` zulassen,
  Zielgruppen `club_members`/`department_members`/`guests`, „Inhalt geändert“ für Einwilligungen erlauben),
  `forms.py`/`views.py`/Templates der Vorlagen, `audience.py` (Zielgruppen), `status.py` (Antwortquelle), `admin.py`,
  Migration

**Interfaces:**
- Consumes: 4a (`catalog`, `audience.organizers_of`, `status.register_answers`, `declarations.answerers_of/answerers`).
- Produces:
  - `models.ConsentRecord(person CASCADE, version→TemplateVersion PROTECT, granted: bool, recorded_at, recorded_by→User
    SET_NULL, recorded_by_name, channel, guardian_name)`; Index (person, version).
  - `audience.persons_for_consent(template, today) -> set[int]` (alle Zielgruppen, deaktivierte Abteilungen ausgenommen,
    feste Zahl Abfragen) und Erweiterung der Zielgruppenauflösung, die `status` nutzt.
  - `status.State` um `GRANTED`, `DECLINED` erweitert (Einwilligung: OPEN, GRANTED, DECLINED).
  - `consents.current(person_ids, templates) -> dict[(person_id, template_id), ConsentRecord | None]` (jüngster gültiger
    Eintrag nach der letzten Version mit „Inhalt geändert“).
  - `consents.answer(person, template, granted: bool, by, *, read_version: int) -> ConsentRecord` (Portal;
    `read_version` muss die aktuelle sein).
  - `consents.record_paper(person, template, granted, by, given_on: date) -> ConsentRecord`.
  - `consents.can_answer(user, person) -> bool` (= `declarations.can_answer`-Regel), `consents.ConsentError`.
- [ ] **Step 1: Tests:** `test_consent_template_audiences` (Vereinsmitglieder nur Verein; Gäste erlaubt; Übungsleiter
  erlaubt), `test_history_and_current_state`, `test_content_change_reopens_consent`, `test_open_without_record`,
  `test_answer_requires_current_version`, `test_who_may_answer` (wie Erklärungen; Leiter 403, Fremde 404 über Service),
  `test_records_audited` (person_id, ohne Vorlagentext), `test_version_locked_after_record` (über `register_usage`),
  `test_audience_query_count`.
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Einwilligungen als Vorlagen und Einträge`.

### Task 2: „Meine Daten“ → „Einwilligungen“ und Volljährigkeit

**Files:**
- Create: Templates `compliance/my_consents.html` (+ Partial für „Meine Daten“), Tests `test_my_consents.py`,
  `test_coming_of_age.py`
- Modify: `portal/people/views.py` + Template „Meine Daten“ (neu `people.services.register_my_data_section(func)`; die
  Seite rendert registrierte Abschnitte für die gewählte Person), `compliance/apps.py`, `views.py`, `urls.py`,
  `notices.py` (Hinweis zum 18. Geburtstag)

**Interfaces:**
- Consumes: Task 1.
- Produces: `people.services.register_my_data_section(func: Callable[[HttpRequest, Person], str | None])` (liefert
  gerendertes HTML oder None); URL `einwilligungen/<person>/<template>/` (GET Text, POST Ja/Nein); Job
  `notices.coming_of_age(today=None)` (täglich, Schlüssel `compliance-adult-<person>-<JJJJ>`, nur Personen mit eigenem
  aktiven Benutzer, die heute 18 werden und von mindestens einer aktiven Einwilligungs-Vorlage betroffen sind).
- [ ] **Step 1: Tests:** `test_my_data_shows_consents_for_person_and_represented`, `test_consent_page_rights`
  (Person/Antwortberechtigte ja, Leiter 403, Fremde 404), `test_answer_and_withdraw_via_page`,
  `test_answerer_switches_on_18th_birthday` (Vortag: Vertreter darf; Geburtstag Ortszeit: nur Person),
  `test_coming_of_age_notice_once`, `test_no_section_without_templates`.
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Einwilligungen unter Meine Daten`.

### Task 3: Einwilligungen auf der Gast-Seite

**Files:**
- Create: Tests `test_guest_consents.py`
- Modify: `portal/events/views.py` + Template Gast-Seite (neu `events.guests.register_guest_page_section(func)`;
  POST-Weiterleitung an registrierte Handler), `compliance/apps.py`, `consents.py` (`answer_as_guest`), Template-Partial

**Interfaces:**
- Consumes: Task 1; `events.guests` (Gast-Seite, `page_open`, Profil).
- Produces: `events.guests.register_guest_page_section(render: Callable[[HttpRequest, GuestProfile], str | None],
  handle: Callable[[HttpRequest, GuestProfile], HttpResponse | None])`; `consents.answer_as_guest(profile, template,
  granted, guardian_name: str, read_version: int) -> ConsentRecord` (Kanal `guest_page`, `recorded_by` leer,
  `recorded_by_name` = Name der Person bzw. „<guardian_name> (erziehungsberechtigt)“).
- [ ] **Step 1: Tests:** `test_guest_page_lists_guest_consents` (nur Vorlagen mit Zielgruppe Gäste beim Veranstalter
  bzw. Verein), `test_guest_adult_by_click`, `test_guest_minor_requires_guardian_name` (auch ohne Geburtsdatum),
  `test_guest_page_closed_after_membership` (R18 aus 2b: keine Einwilligungen mehr, POST 404),
  `test_guest_consent_deleted_with_guest` (Gast-Löschjob nach 90 Tagen löscht Einträge mit; keine Bindung),
  `test_guest_consent_audited`.
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Einwilligungen von Gästen`.

### Task 4: Übersicht, Papier und Erinnerungen

**Files:**
- Modify: `overview.py` + Template (Einwilligungs-Vorlagen mit Zahlen eingewilligt/abgelehnt/offen, Personen),
  `consents.py` (Papier-Rechte), Views/Templates Papier-Erfassung für Einwilligungen, `notices.py` (Erinnerung „Neue
  Fassung“ bzw. offen bei Einwilligungen nur an Antwortberechtigte, einmal je Version, nur Versionen < 60 Tage), Tests
  `test_consent_overview.py`, `test_consent_paper.py`, `test_consent_notices.py`

**Interfaces:**
- Consumes: Tasks 1–3; `overview.rows`, `rights.can_manage_templates`.
- Produces: URL `einwilligungen/papier/<template>/<person>/`; Schlüssel `compliance-consent-<version>-<person>`.
- [ ] **Step 1: Tests:** `test_overview_consent_counts_and_rights` (Leiter und Administratoren sehen, Administratoren
  können Papier erfassen, Übungsleiter 403), `test_club_consent_listed_once_per_person`, `test_paper_grant_and_withdraw`
  (Kanal `paper`, Name der erfassenden Person, Datum), `test_paper_rights_department_persons`,
  `test_consent_reminder_once_per_version`, `test_no_reminder_for_old_versions`, `test_overview_query_count`.
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Übersicht und Papier für Einwilligungen`.

### Task 5: Aufbewahrung und Auskunft

**Files:**
- Modify: `retention.py`, `audience.export_person`/Export-Registrierung, Tests `test_consent_retention.py`,
  `test_consent_export.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `retention.run` liefert zusätzlich `"consents"`.
- [ ] **Step 1: Tests:** `test_retention_keeps_latest`, `test_withdrawn_entries_three_years`
  (abgelöster Eintrag vom 15.03.2026, Ablösung 01.04.2026 ⇒ gelöscht ab 01.04.2029), `test_latest_kept_even_if_declined`,
  `test_export_lists_consent_history` (Vorlage, Version, Ja/Nein, Zeitpunkt, Weg, ggf. erziehungsberechtigt; ohne Text).
- [ ] **Step 2–4:** FAIL, umsetzen, Prüfkette grün.
- [ ] **Step 5:** Commit `feat: Aufbewahrung und Auskunft für Einwilligungen`.

### Task 6: Demodaten, E2E, Hilfe und Doku

**Files:**
- Modify/Create: `portal/compliance/demo.py` (Vereinsvorlage „Fotos und Veröffentlichung“ für Vereinsmitglieder und
  Gäste, Platzhaltertext; Einwilligung durch Elternteil für Mia, Widerruf einer Person, eine Gast-Einwilligung),
  Seed-Test, `e2e/einwilligungen.spec.ts` (Vorlage anlegen, über „Meine Daten“ einwilligen und widerrufen, Papier
  erfassen, Gast-Seite mit Name der erziehungsberechtigten Person), `e2e/pages.spec.ts` (neue Seiten mit axe), Hilfe:
  Kapitel `nachweise.html` → „Erklärungen, Nachweise und Einwilligungen“ erweitern, `meine-daten`-Kapitel, Gast-Bezug,
  Screenshots; `docs/adr/0017-einwilligungen.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md` (App-Beschreibung, Begriffe
  „Einwilligung“, „einwilligen“, „widerrufen“, „auf Papier erfasst“)
- [ ] **Step 1:** Demodaten und Seed-Test.
- [ ] **Step 2:** E2E über `e2e-runner`; Referenzbilder bei gewollten Änderungen neu.
- [ ] **Step 3:** `docs-writer`: Hilfe, ADR, Architektur, CLAUDE.md-Vorschlag (Hauptsitzung übernimmt).
- [ ] **Step 4:** `npm run help:screenshots`, ganze Prüfkette.
- [ ] **Step 5:** Commit `docs: Hilfe, ADR und Demodaten für Einwilligungen`.

### Abschluss

- [ ] Prüfkette aus CLAUDE.md, E2E grün, Gesamtprüfung (Opus) ohne offene Critical/Important.
- [ ] Draft-PR „Etappe 4b – Einwilligungen“ gegen `main`.
