# Etappe 5 – Datenschutz vollständig Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Auskunft als Seite, PDF und JSON; Personen ohne Grund für die Speicherung werden nach Frist gelöscht (mit
Nachricht und Löschsperre für Abrechnungen); „Person löschen“ auf Wunsch; Vertretungen enden mit der Volljährigkeit;
Abschluss von Hilfe und Betriebsdoku.

**Architecture:** Neue App `portal.privacy` (`lifecycle.py` Vormerken und Fristen, `deletion.py` Löschen, `export.py`
Auskunft, `majority.py` Volljährigkeit, `rights.py`). `privacy` darf alle bestehenden Apps importieren; keine
bestehende App importiert `privacy`. In `people` kommen drei kleine Registrierungen für Anzeige und Aktionen an Liste
und Personenseite; „Meine Daten“ nutzt die vorhandene `register_my_data_section`. Fremdschlüssel von Abrechnungen und
Stundensätzen auf die Person werden `CASCADE`.

**Tech Stack:** Django 6.1, SQLite, Tailwind/DaisyUI, fpdf2, pytest, Playwright+axe.

**Spec:** `docs/superpowers/specs/2026-12-23-etappe-5-datenschutz-design.md` (bindend).

## Global Constraints

- Alles aus `CLAUDE.md` (Rechte serverseitig über `people.rights`, 404 außerhalb der Sicht, 403 sichtbar ohne Recht;
  Audit mit `portal.core.audit.log` und `person_id`; `PortalAdmin` für neue Modelle (nur lesend); CSP, DaisyUI,
  Hinweise nie gelb; Hilfe im selben PR; axe für neue Seiten; test-first; Vereinsneutralität; keine Herkunftsbezüge;
  Du-Form; Begriffe „Benutzer“, „Person“, „Vertreter“, „Gast“).
- **Tragend** (Spec 5.1): aktive Vereinsmitgliedschaft (kein Austritt oder Austritt ≥ heute), aktiver
  Abteilungszeitraum, eine Rolle (`RoleAssignment`, auch Gast), Vertreter einer getragenen, nicht volljährigen
  Person, fest eingeteilt in einem Zeitplan mit `valid_until` leer oder ≥ heute. Nicht tragend: Benutzer, Antworten
  aus `compliance`, Abrechnungen, Sätze, Teilnahmen, Favoriten, Abos. In der Oberfläche heißt das „Grund für die
  Speicherung“.
- **Vormerken:** Löschdatum = Wegfall + 3 Monate (gleicher Kalendertag, sonst Monatsletzter); bei Vereinsaustritt ist
  der Wegfall das Austrittsdatum, wenn danach nichts trägt. **Mindestfrist:** Löschdatum frühestens Tag der Nachricht
  + 1 Monat. Trägt wieder etwas ⇒ Vormerkung weg; neue Vormerkung ⇒ neue Nachricht.
- **Nachricht beim Vormerken** direkt per Mail, einmal je Vormerkung, an: Benutzer der Person (auch deaktiviert),
  sonst die aktiven Benutzer ihrer Vertreter, sonst `Person.email`; ohne Empfänger keine Nachricht. Inhalt:
  Löschdatum, Auskunft bis dahin abrufbar bzw. beim Verein anzufragen.
- **Löschsperre:** Abrechnung `submitted` ⇒ Sperre ohne Ende („wartet auf Freigabe einer Abrechnung“); `approved` ⇒
  bis einschließlich Monatsletzter des Monats nach `decided_at` (Ortszeit) („wartet bis TT.MM.JJJJ (Abrechnung)“);
  `returned` sperrt nicht. Gilt automatisch und auf Wunsch.
- **Löschen:** nur über `privacy.deletion.delete_person`; Dateien über die vorhandenen `post_delete`-Handler (je
  Objekt löschen, kein Queryset-`delete()` an Stellen mit Dateien umgehen). Audit: `audit.forget_person`, bei Benutzer
  `audit.forget_user`, danach ein Eintrag „Person gelöscht (<Grund>)“ mit `person_id`, ohne Namen. Gründe: „3 Monate
  nach Wegfall des Grundes für die Speicherung“, „auf Wunsch“. Gelöschte Benutzer bekommen eine Mail mit dem Grund.
- **Auf Wunsch:** nur Vereinsleiter und Vereinsadministratoren, auch aktive Personen; nicht die eigene Person, nicht
  der letzte Vereinsadministrator (`accounts.services.is_last_admin`); Bestätigungsseite mit Liste und Warnungen.
- Gäste: der bestehende Gast-Löschjob (`events.guests.cleanup`) bleibt fachlich unverändert.
- **Volljährigkeit:** Vorankündigung einen Monat vor dem 18. Geburtstag über `notify_person` (Schlüssel
  `privacy-majority-<person>-<JJJJ>`, Nachholen bis 7 Tage); am 18. Geburtstag (Ortszeit) Vertretungen lösen,
  protokolliert „automatisch: volljährig“.
- **Auskunft:** eigene Person und vertretene (nicht volljährige) Personen; Vereinsleiter/-administratoren für jede
  Person; sonst 404. Ohne Geheimnisse (Passwort-Hash, Passkey-Schlüssel, Tokens, Schlüssel von Gast-Seite,
  Schnellzugang, Kalender-Abo) und ohne Dateiinhalte. Seite, PDF (fpdf2), JSON. Jeder Abruf protokolliert.
- Namen in Datensätzen anderer Personen (Freigebende, Prüfende, Erfassende, erziehungsberechtigte Person) bleiben.
- Jobs über `portal.core.scheduler.register_daily`; eine kurze Transaktion je Person.
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Austritt rückwirkend vor 5 Monaten eingetragen:** Vormerkung mit Löschdatum heute + 1 Monat, nicht sofortige
   Löschung – Task 1 (`test_minimum_notice_period`).
2. **Ausgetretenes Mitglied ist noch Vertreter eines minderjährigen Mitglieds:** nicht vorgemerkt; am 18. Geburtstag
   des Kindes vorgemerkt – Tasks 1 und 4 (`test_representative_of_carried_minor_is_carried`,
   `test_representative_marked_after_majority`).
3. **Abrechnung am 15.03. freigegeben, Person seit Januar fällig:** Löschung erst ab 01.05. – Task 2
   (`test_hold_until_end_of_following_month`).
4. **Abteilungsleiter ruft Auskunft einer Person seiner Abteilung auf:** 404 – Task 5 (`test_export_rights`).
5. **Person mit Nachweis-Anhang wird gelöscht:** Datei ist nach dem Commit weg, bei Abbruch bleibt sie – Task 2
   (`test_delete_removes_proof_files`).

---

### Task 1: App `privacy`, Grund für die Speicherung und Vormerkung

**Files:**
- Create: `portal/privacy/` (`__init__.py`, `apps.py`, `models.py`, `admin.py`, `lifecycle.py`, `holds.py`,
  `templates/privacy/email/scheduled.{txt,html}`, `migrations/`, `tests/test_lifecycle.py`, `tests/test_holds.py`)
- Modify: `portal/settings.py` (`INSTALLED_APPS`), `portal/billing/models.py` (`Claim.person`, `HourlyRate.person` →
  `CASCADE`) + Migration

**Interfaces:**
- Produces:
  - `models.DeletionSchedule(person OneToOne CASCADE, unbound_since: date, due_on: date, notice_sent_at: datetime |
    None, created_at)`.
  - `lifecycle.carried_ids(person_ids: Iterable[int] | None, today: date) -> set[int]` (feste Zahl Abfragen).
  - `lifecycle.unbound_since(person, today) -> date` (Austrittsdatum bzw. spätestes Ende eines Zeitraums/einer
    Vertretung, sonst `today`).
  - `lifecycle.due_date(unbound_since: date, notice_on: date) -> date` (3 Monate, Monatsende, Mindestfrist).
  - `lifecycle.refresh(today: date | None = None) -> tuple[int, int]` (neu vorgemerkt, aufgehoben); Job
    `refresh_job` über `register_daily`; schickt die Nachricht nach dem Commit, setzt `notice_sent_at`.
  - `lifecycle.schedule_of(person) -> DeletionSchedule | None`, `lifecycle.schedules(person_ids) -> dict[int,
    DeletionSchedule]`.
  - `holds.hold_of(person, today) -> Hold | None` mit `Hold(until: date | None, text: str)`;
    `holds.holds(person_ids, today) -> dict[int, Hold]`; `holds.register_hold(func)` für weitere Sperren.

- [ ] **Step 1: Tests schreiben** – `test_member_is_carried`, `test_left_member_marked_three_months_after_leaving`
  (Austritt 31.01. ⇒ 30.04.), `test_minimum_notice_period`, `test_representative_of_carried_minor_is_carried`,
  `test_fixed_schedule_trainer_is_carried` (abgelaufener Zeitplan trägt nicht), `test_user_alone_does_not_carry`,
  `test_mark_removed_when_role_returns`, `test_notice_recipients` (deaktivierter Benutzer, Vertreter, `Person.email`,
  keiner), `test_notice_sent_once`, `test_refresh_query_count`, `test_hold_submitted_claim`,
  `test_hold_until_end_of_following_month`, `test_returned_claim_does_not_hold`, `test_billing_cascade`.
- [ ] **Step 2: FAIL-Lauf** `uv run pytest portal/privacy -q`.
- [ ] **Step 3: Umsetzen** wie Interfaces; Audit „Löschung vorgemerkt zum TT.MM.JJJJ“ bzw. „Vormerkung aufgehoben“
  (`Area` neu oder vorhandenes `people`). Admin nur lesend.
- [ ] **Step 4: Grün** inkl. ganzer Suite, `makemigrations --check`.
- [ ] **Step 5: Commit** `feat: Personen ohne Grund für die Speicherung vormerken`.

### Task 2: Löschen (automatisch und Service)

**Files:**
- Create: `portal/privacy/deletion.py`, `templates/privacy/email/deleted.{txt,html}`, `tests/test_deletion.py`
- Modify: `portal/privacy/apps.py` (Job), ggf. `portal/people/csv_import.py` (nur Test, falls die Regel schon greift)

**Interfaces:**
- Consumes: Task 1 (`schedules`, `holds`).
- Produces:
  - `deletion.preview(person) -> Preview` (Zählungen je Bereich, Benutzer ja/nein, Warnungen: aktive Mitgliedschaft,
    Rollen, Zeitpläne mit Namen, vertretene Personen; `hold`).
  - `deletion.delete_person(person, by: User | None, reason: str) -> None`; wirft `DeletionBlocked` bei Sperre,
    eigener Person oder letztem Vereinsadministrator.
  - `deletion.run(today: date | None = None) -> int` (fällige, nicht gesperrte Vormerkungen löschen); Job.

- [ ] **Step 1: Tests** – `test_delete_cascades_everything` (Mitgliedschaften, Rollen, Benutzer, Teilnahmen,
  Abrechnungen, Sätze, Erklärungen, Nachweise, Einwilligungen, Push-Abos), `test_delete_removes_proof_files`,
  `test_audit_after_delete` (nur ein namenloser Eintrag; Handelnder in fremden Einträgen „gelöschter Benutzer“),
  `test_deleted_user_gets_mail`, `test_run_deletes_due_only`, `test_run_respects_hold`,
  `test_last_admin_never_deleted`, `test_csv_import_does_not_recreate_left_person`, `test_preview_lists_warnings`.
- [ ] **Step 2–4:** FAIL, umsetzen (eine Transaktion je Person), grün.
- [ ] **Step 5: Commit** `feat: Personen nach Frist und auf Wunsch löschen`.

### Task 3: Oberfläche: Personenliste, Personenseite, „Person löschen“

**Files:**
- Create: `portal/privacy/views.py`, `urls.py`, `rights.py`, `templates/privacy/delete_confirm.html`,
  `tests/test_views.py`
- Modify: `portal/people/services.py` (+ `register_person_notes(func)`, `person_notes(person_ids) -> dict[int,
  list[str]]`, `register_person_actions(func)`, `person_actions(request, person) -> list[tuple[str, str]]`,
  `register_person_filter(key, label, func)`), `portal/people/views.py` und Templates `person_list.html`,
  `person_detail.html`, `portal/urls.py`, `e2e/pages.spec.ts`

**Interfaces:**
- `rights.can_delete(user, person) -> bool` (Vereinsleiter/-administrator, nicht eigene Person).
- URL `personen/<pk>/loeschen/` (GET Bestätigung, POST löschen ⇒ Personenliste mit Erfolgsmeldung); 404 ohne Sicht,
  403 sichtbar ohne Recht; Sperre ⇒ Seite zeigt Grund, Knopf fehlt, POST 403.
- Liste: Badge `badge-ghost` „Löschung am TT.MM.JJJJ“ bzw. „Löschung wartet …“, Filter „Löschung vorgemerkt“
  (Schlüssel `loeschung`); Personenseite: Hinweis mit Datum und Grund; Menü „Weitere Aktionen“ → „Person löschen“.

- [ ] **Step 1: Tests** – `test_delete_page_rights`, `test_delete_page_shows_warnings`, `test_delete_blocked_by_hold`,
  `test_list_badge_and_filter` (feste Abfragezahl), `test_people_does_not_import_privacy` (Import-Prüfung).
- [ ] **Step 2–4:** FAIL, umsetzen, grün, `npm run css`; Seite in `pages.spec.ts` eintragen.
- [ ] **Step 5: Commit** `feat: Person löschen und Vormerkungen anzeigen`.

### Task 4: Volljährigkeit

**Files:**
- Create: `portal/privacy/majority.py`, `tests/test_majority.py`
- Modify: `portal/privacy/apps.py`, ggf. `portal/people/services.py` (`unlink_representation(..., how=...)`, falls
  der Protokolltext fehlt)

**Interfaces:**
- `majority.announce(today) -> int`, `majority.end_representations(today) -> int`; ein Job `daily` (erst Lösen, dann
  `lifecycle.refresh`-Reihenfolge beachten: Job-Reihenfolge so, dass Vertreter am selben Tag vorgemerkt werden).

- [ ] **Step 1: Tests** – `test_announcement_month_before` (inkl. 31.03. ⇒ 28./29.02., Nachholen 7 Tage, einmal je
  Jahr), `test_announcement_mentions_invitation` (Kind ohne Benutzer), `test_representation_ends_on_birthday`
  (23:30/00:30 Ortszeit), `test_without_birth_date_nothing_ends`, `test_representative_marked_after_majority`.
- [ ] **Step 2–4:** FAIL, umsetzen, grün.
- [ ] **Step 5: Commit** `feat: Vertretung endet mit der Volljährigkeit`.

### Task 5: Auskunft

**Files:**
- Create: `portal/privacy/export.py`, `pdf.py`, Templates `export.html`, `_my_data_export.html`,
  `tests/test_export.py`
- Modify: `portal/privacy/views.py`, `urls.py`, `apps.py` (`people.services.register_my_data_section`),
  `portal/people/services.py` nur falls ein Stammdaten-Export fehlt, `e2e/pages.spec.ts`

**Interfaces:**
- `export.collect(person, today) -> dict[str, Any]` mit festen Abschnitten (Person, Mitgliedschaft, Abteilungen,
  Felder, Rollen, Vertretungen, Benutzer, Einladungen, die Teile aus `events.services.export_person` inkl. der dort
  angemeldeten, Protokoll, Löschung vorgemerkt).
- `rights.can_export(user, person) -> bool`.
- URLs `auskunft/<pk>/`, `auskunft/<pk>/pdf/`, `auskunft/<pk>/json/`; Abruf protokolliert („Auskunft abgerufen“,
  Format).
- Abschnitt unter „Meine Daten“ mit Links für die gewählte Person; Link „Auskunft“ auf der Personenseite für
  Vereinsleitung (über `register_person_actions`).

- [ ] **Step 1: Tests** – `test_export_contains_all_sections`, `test_export_without_secrets` (Hash, Passkey-Schlüssel,
  Tokens, Schlüssel von Gast-Seite/Schnellzugang/Kalender-Abo kommen im JSON nicht vor), `test_export_rights`,
  `test_export_pdf_renders` (Umlaute, lange Listen), `test_export_logged`, `test_export_query_count`.
- [ ] **Step 2–4:** FAIL, umsetzen, grün; Seiten in `pages.spec.ts`.
- [ ] **Step 5: Commit** `feat: Auskunft als Seite, PDF und JSON`.

### Task 6: Demodaten, E2E, Hilfe, Betrieb, ADR

**Files:** `portal/privacy/demo.py` (eine ausgetretene, vorgemerkte Person; eine Person mit Löschsperre), Seed-Test,
`e2e/datenschutz.spec.ts` (Auskunft als PDF herunterladen, Person löschen mit Bestätigung), `e2e/hilfe.spec.ts`,
Hilfe-Kapitel `datenschutz.html` (neu, für alle) und Durchsicht aller Kapitel, `docs/betrieb.md` (Fristen, Backups,
Inbetriebnahme, Kasse), `docs/adr/0018-datenschutz-auskunft-und-loeschen.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md`
(App `portal.privacy`, Regel „Datenschutz“ ergänzen).

- [ ] **Step 1:** Demodaten und Seed-Test.
- [ ] **Step 2:** E2E über `e2e-runner`.
- [ ] **Step 3:** `docs-writer`: Hilfe, Betrieb, ADR, Architektur, CLAUDE.md-Vorschlag.
- [ ] **Step 4:** `npm run help:screenshots`, ganze Prüfkette.
- [ ] **Step 5: Commit** `docs: Hilfe, Betrieb und ADR zum Datenschutz`.

### Abschluss

Gesamtprüfung des Codes (Opus) und Fix-Welle vor Task 6; danach Prüfkette, Draft-PR „Etappe 5 – Datenschutz“.
