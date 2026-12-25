# Mitgliedschaft – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Neue App `portal.membership`: Mitgliedsanträge (öffentlich und unter „Ich“) mit Entscheidung durch
Vereinsleiter, Austritt nach konfigurierbaren Kündigungsregeln, Vereins- und Abteilungstarife, SEPA-Mandate mit
verschlüsselten Bankdaten und Export.

**Architecture:** Eigene App nach dem Muster von `shop`/`billing`: Fachlogik in `services.py` (Anträge, Entscheidung),
`resignation.py` (Austritt, Kündigungsregeln), `tariffs.py`, `mandates.py`; Rechte in `rights.py`. Personen und
Mitgliedschaften entstehen nur über `people.services`; Einwilligungen über `compliance.consents`; Einladung über
`accounts.services.invite`. Anbindung an Menü, „Zu tun“, Benachrichtigungen, Demodaten über Registrierungen;
`privacy` importiert `membership` für Auskunft, Löschen und Löschsperre.

**Tech Stack:** Django 6.1, SQLite, cryptography (Fernet), Tailwind/DaisyUI, openpyxl über `core.xlsx`, Playwright mit axe.

**Spec:** `docs/superpowers/specs/2026-12-24-mitgliedschaft-design.md`

## Global Constraints

- Begriffe wörtlich: „Mitgliedsantrag“, „Mitglied werden“, „Annehmen“, „Ablehnen“, „Austritt erklären“,
  „Kündigungsregeln“, „Tarif“, „Vereinstarif“, „Abteilungstarif“, „SEPA-Mandat“, „Mandatsreferenz“, „Gläubiger-ID“,
  „Kontoinhaber“, „Tarif prüfen“, „Mitgliedsanträge annehmen“, „Alter für Tarife“ („Jahrgang“, „Geburtsdatum“).
- Entscheiden, Austritte korrigieren/zurücknehmen/eintragen, Tarife, Kündigungsregeln, Mandatstext, Gläubiger-ID,
  Papier-Mandate, volle IBAN, Export: **nur Vereinsleiter** (`people.rights.is_club_head`). Vereinsadministratoren
  sehen Anträge und Austritte, entscheiden nie (ADR 0006), IBAN nur maskiert.
- Bei Minderjährigen (`people.services.is_adult` False) handeln nur Vertreter (Antrag unter „Ich“, Austritt,
  Bankverbindung); Volljährige selbst und ihre Vertreter.
- IBAN und Kontoinhaber verschlüsselt mit dem Geheimschlüssel des Portals (gemeinsamer Helfer `portal.core.crypto`
  mit `encrypt(text) -> str`, `decrypt(token) -> str`; `club.models._fernet` darauf umstellen, Verhalten gleich).
  Maske: `•••• 1234` (letzte vier Stellen). Volle IBAN nur in Vereinsleiter-Ansicht nach Klick „IBAN anzeigen“ und
  im Export, jeweils `audit.log`. Nie in Mails, Benachrichtigungen, Protokolltexten, technischer Verwaltung.
- IBAN-Prüfung: Länderformat und Prüfziffer (ISO 13616, mod 97); Speicherung ohne Leerzeichen, Großbuchstaben.
- Mandatsreferenz: `M-<JJJJ>-<NNNNN>` fortlaufend, nie neu vergeben (Zähler wie `shop.OrderNumber`).
- Öffentliches Formular: nur wenn „Mitgliedsanträge annehmen“ an; E-Mail-Bestätigung (Link, 7 Tage gültig);
  Begrenzung 5 Anträge je IP-Hash und Stunde (Muster `events.GuestSignupLog`/`guests.ip_hash`); Honeypot-Feld; keine
  Auskunft, ob jemand schon existiert.
- Austrittsdatum: frühestes Ende des konfigurierten Termins (Monat, Quartal, Halbjahr, Jahr) am oder nach
  Eingangsdatum + Frist in Monaten. Abteilungsregel vor Vereinsregel.
- Alle Änderungen mit `portal.core.audit.log` (neuer `Area.MEMBERSHIP = "membership", "Mitgliedschaft"`), personen-
  bezogene mit `person_id`.
- Oberfläche wie CLAUDE.md (layouts/page.html, Bereiche, `register_menu`, keine Inline-Skripte, DaisyUI, Badges nie
  gelb); feste Abfragezahlen auf Listen und „Zu tun“; neue Modelle in `admin.py` mit `PortalAdmin`, Bankfelder als
  `secret_fields`/nur maskiert lesend.
- Vereinsneutral; Deutsch, Du-Form; Sub-Agenten committen nicht; Prüfkette aus CLAUDE.md.

## Review Focus

- Antrag für eine Person, die schon Vereinsmitglied ist (unter „Ich“ für weitere Abteilung) → nur die Abteilung wird
  beantragt, keine doppelte Vereinsmitgliedschaft; Annehmen nutzt die bestehende Person.
- Zwei Austritte für dieselbe Mitgliedschaft (Doppelklick, zwei Vertreter) → genau einer wirkt, der zweite bekommt die
  Meldung „Der Austritt ist bereits erklärt.“
- Austritt aus einer Abteilung, deren Vereinsaustritt früher wirkt → Abteilungsdatum höchstens Vereinsdatum.
- Bestätigungslink abgelaufen oder doppelt geöffnet → verständliche Seite, kein zweiter Antrag, kein 500.
- Geheimschlüssel gewechselt → Entschlüsseln scheitert sauber: Anzeige „Bankdaten nicht lesbar (Geheimschlüssel
  geändert)“, Export markiert die Zeile, kein 500.

---

### Task 1: App, Einstellungen, Tarife, Kündigungsregeln, Verschlüsselung

**Files:** `portal/membership/{apps,models,admin,rights,tariffs,settings_forms,menu,views,urls}.py`, Templates,
Migration `0001_initial`, `portal/core/crypto.py`, `portal/club/models.py` (auf `core.crypto`), `portal/core/models.py`
(`Area.MEMBERSHIP`) + Migration, `portal/core/areas.py` (Slots), `portal/settings.py`, `portal/urls.py`, Tests.

**Produces:**
- `MembershipSettings` (ein Eintrag): `accepting` bool (False), `creditor_id` (Gläubiger-ID, Format DE..
  geprüft), `mandate_text` (Standardtext SEPA-Basislastschrift mit Platzhaltern nur für Gläubiger-ID, Vereinsname,
  Mandatsreferenz), `age_mode` (`year` „Jahrgang“ Vorgabe | `birthdate` „Geburtsdatum“).
- `NoticeRule(department OneToOne null unique, months 0–24, period month|quarter|half_year|year, text)`.
- `Tariff(department null, name, amount Decimal(8,2), interval yearly|half_yearly|quarterly|monthly, max_age null,
  min_age null, is_active, position)`.
- `rights.is_head(user) -> bool`, `rights.can_view_requests(user) -> bool` (Vereinsleiter oder -administrator).
- `tariffs.age_for_tariffs(person, on: date) -> int` (nach `age_mode`), `tariffs.fitting(department, person, on) ->
  list[Tariff]`, `tariffs.save_tariff(...)`, Kündigungsregeln speichern.
- Seiten im Bereich „Verein“: „Mitgliedschaft“ mit Reitern „Anträge“, „Austritte“ (zunächst leer), „Tarife“,
  „Kündigungsregeln“, „SEPA“ (Gläubiger-ID, Mandatstext), „Einstellungen“ (Mitgliedsanträge annehmen – Einschalten
  nur, wenn Gläubiger-ID, ein aktiver Vereinstarif, die Kündigungsregel des Vereins und `Club.privacy_url`
  gepflegt; Alter für Tarife; Link und
  QR-Code zum Antragsformular wie beim Schnellzugang).

- [ ] **Step 1: Tests**
  - `test_crypto_roundtrip_and_club_password_unchanged` (SMTP-Passwort wie vorher lesbar).
  - `test_only_club_head_edits` (Vereinsleiter ja; Vereinsadministrator sieht Reiter, POST 403; Abteilungsleiter 404).
  - `test_accepting_requires_prerequisites` (Fehlermeldungen je fehlender Voraussetzung).
  - `test_age_for_tariffs_year_vs_birthdate` (geb. 2009-12-31: am 2027-06-01 Jahrgang 18, Geburtsdatum 17).
  - `test_fitting_tariffs_by_age` und `test_creditor_id_validation`; Audit-Einträge; Menü-Paritätstest.
- [ ] **Step 2–4:** rot, umsetzen, grün.

### Task 2: Austritt und Kündigungsregeln

**Consumes:** Task 1. **Produces** (`resignation.py`, neue Services in `people.services`):
- `notice_rule_for(department | None) -> NoticeRule | None`, `leave_date(department | None, received: date) -> date`.
- Modell `Resignation(person, department null, received_on, left_on, declared_by User null, by_head bool,
  ended_departments JSON, withdrawn_at null, acknowledged_at null, created_at)`.
- `declare(person, department | None, *, by, received: date | None = None) -> Resignation` – Rechte (Minderjährige
  nur Vertreter; Vereinsleiter auch für alle), ruft `people.services.leave_club` / `leave_department`, merkt beendete
  Abteilungen, Mail „Eingangsbestätigung“ an Person bzw. Vertreter (direkt per Mail wie andere Bestätigungen).
- `people.services.change_left_on(membership, left_on, by)` und `people.services.undo_leave(membership, by)`
  (protokolliert, Rollen-Wirkung wie `leave_*`), genutzt von `resignation.change_date` und `resignation.withdraw`
  (stellt nur `ended_departments` wieder her, Mandat lebt wieder auf – Hook für Task 5).
- Seiten: „Ich“ → „Mitgliedschaft“ (eigene und Familie, je Mitgliedschaft Tarif und „Austritt erklären“ mit
  Vorschau des Datums und Hinweistext); „Verein“ → Reiter „Austritte“ (neu, zur Kenntnis nehmen, Datum ändern,
  zurücknehmen, „Austritt eintragen“).

- [ ] **Step 1: Tests**
  - `test_leave_date` parametrisiert: Frist 3 Monate, Quartalsende, Eingang 2027-01-15 → 2027-06-30; Frist 0,
    Monatsende, Eingang 2027-01-31 → 2027-01-31; Jahresende, Eingang 2027-09-30, Frist 3 → 2027-12-31; Frist 3,
    Eingang 2027-10-02 → 2028-12-31; Abteilungsregel vor Vereinsregel.
  - `test_club_resignation_ends_departments_same_date`, `test_department_date_capped_by_club_date`.
  - `test_minor_cannot_declare_self` (403), Vertreter kann; volljährige Person selbst und Vertreter.
  - `test_double_declaration_message` (Review Focus), `test_withdraw_restores_only_ended`, `test_change_date`.
  - `test_admin_sees_not_acts`; Mail ohne Bankdaten; Audit; Zu-tun-Eintrag „N Austritte zur Kenntnis nehmen“.
- [ ] **Step 2–4:** rot, umsetzen, grün.

### Task 3: Antragsformular (öffentlich und unter „Ich“)

**Consumes:** Task 1–2. **Produces:**
- Modelle `MembershipRequest(status draft|submitted|accepted|rejected|partly, applicant data JSON (Person-Felder),
  guardian data JSON null, email, confirm_token, confirmed_at, submitted_by User null, decided_by, decided_at,
  reject_reason, consents JSON, mandate fields (verschlüsselt), mandate_text snapshot, ip_hash, created_at)` und
  `RequestItem(request, department null, tariff, decision pending|accepted|rejected, joined_on null, reason)`.
- `services.submit_public(data, *, ip) -> MembershipRequest` (Begrenzung, Honeypot, Mail mit Bestätigungslink),
  `services.confirm(token) -> MembershipRequest | None`, `services.submit_own(person | None, data, *, by)` (unter
  „Ich“, ohne Mailbestätigung, Rechte wie Austritt).
- Formular mehrstufig (Person → Mitgliedschaften und Tarife (nur `tariffs.fitting`) → Einwilligungen (Vorlagen nach
  Spec-Call) → SEPA-Mandat (Kontoinhaber, IBAN, BIC optional, Zustimmung zum angezeigten Mandatstext) →
  Zusammenfassung mit Kündigungsregeln und Datenschutzerklärung); Minderjährige mit erziehungsberechtigter Person;
  Abteilung nur mit Verein (bestehend oder beantragt). Schritte ohne JavaScript nutzbar, Zwischenstand in der Sitzung.
- Ausgeschaltet → Seite „Zurzeit nehmen wir keine Anträge über das Portal an.“ (Hinweis auf Kontakt-Mail).

- [ ] **Step 1: Tests**
  - `test_public_form_off_shows_notice`, `test_rate_limit_and_honeypot`, `test_confirm_link_once_and_expired`
    (Review Focus), `test_iban_validation`, `test_minor_requires_guardian`, `test_department_requires_club`,
    `test_existing_member_requests_department_only` (Review Focus), `test_no_existence_leak` (gleiche Antwort für
    bekannte und unbekannte E-Mail), `test_minor_with_login_cannot_submit_own`; Mandat verschlüsselt in der DB.
- [ ] **Step 2–4:** rot, umsetzen, grün.

### Task 4: Entscheidung durch die Vereinsleitung

**Consumes:** Task 1–3. **Produces:**
- `services.duplicates(request) -> list[Person]` (gleicher Name + Geburtsdatum, gleiche E-Mail; auch Gäste; auch für
  die erziehungsberechtigte Person).
- `services.decide(request, *, items: dict[item_id, (accept: bool, joined_on, tariff, reason)], target: Person | None,
  field_choices: dict[str, "keep"|"take"], guardian_target: Person | None, by) -> MembershipRequest` – nur
  Vereinsleiter; legt an/ergänzt (`people.services.create_person`, Felder je Wahl), beendet Gast-Rolle über neuen
  Service `events.guests.end_guest(person, by)`, `join_club`/`join_department`, Tarifzuordnung, Vertretung
  (`link_representative`), Einwilligungen (`compliance.consents.record_application(...)` – neuer Service, der den
  Eintrag wie „im Antrag erteilt“ speichert), Mandat (Task 5 `mandates.create_from_request`), Einladung (`invite`).
  Teilannahme möglich. Benachrichtigungen: Ergebnis an Antragsteller (Mail), neue Mitglieder an die Abteilungsleitung.
- Seiten: Reiter „Anträge“ (offen/entschieden), Seite eines Antrags mit Doppelungen und Feldvergleich.
- „Zu tun“ Vereinsleiter: „N Mitgliedsanträge entscheiden“.

- [ ] **Step 1: Tests** – Anlage neu, Zusammenführen mit Feldwahl, Gast wird Mitglied (Rolle Gast endet),
  Minderjährig mit vorhandenem Elternteil (nur Vertretung), Teilannahme, Ablehnung mit Begründung, Administrator 403,
  Abteilungsleitung 404, Einladung verschickt, Einwilligungen eingetragen, „Zu tun“ mit fester Abfragezahl.
- [ ] **Step 2–4:** rot, umsetzen, grün.

### Task 5: Tarife und Mandate an der Person, Export

**Consumes:** Task 1–4. **Produces** (`mandates.py`, `tariffs.py`):
- `TariffAssignment(person, department null, tariff, since)` eindeutig je (person, department);
  `tariffs.assign(person, department, tariff, *, by)`.
- `Mandate(person, holder (enc), iban (enc), bic, reference unique, granted_on, kind request|own|paper, text
  snapshot, ended_on null, ended_reason)`; `mandates.create_from_request(...)`, `mandates.replace(person, holder, iban,
  bic, *, by)` (unter „Meine Daten“, altes endet), `mandates.record_paper(...)`, `mandates.end_for_resignation(...)` und
  Wiederaufleben bei Rücknahme (Hook aus Task 2), `mandates.masked(m)`, `mandates.reveal(m, *, by) -> str` (Audit).
- Personenseite: Tarif je Mitgliedschaft (Vereinsleiter ändert), Mandat maskiert, „IBAN anzeigen“ (nur Vereinsleiter,
  POST, Audit); Abteilungsleitung sieht den Tarif ihrer Abteilungsmitgliedschaft. „Meine Daten“: Abschnitt
  „Bankverbindung“ (Minderjährige nur lesend, Vertreter ändern).
- „Zu tun“ Vereinsleiter: „N Tarife prüfen“ (Altersgrenze passt nicht mehr, nach `age_mode`, feste Abfragezahl);
  „N neue Bankverbindungen“ (zur Kenntnis).
- Export (Reiter „SEPA“): Excel mit Spalten der Spec, Stichtag, Filter „nur mit Mandat“, Audit; Zeile mit nicht
  entschlüsselbaren Daten markiert (Review Focus).

- [ ] **Step 1: Tests** – Maskierung überall (Personenseite, Meine Daten, Admin, Benachrichtigungstexte), reveal nur
  Vereinsleiter + Audit, replace beendet altes Mandat, Austritt beendet/Rücknahme belebt, Tarif prüfen bei beiden
  Altersmodi, Export-Spalten und Audit, falscher Geheimschlüssel → sauber markiert.
- [ ] **Step 2–4:** rot, umsetzen, grün.

### Task 6: Datenschutz

**Files:** `portal/membership/services.py` (`export_person`), `portal/privacy/{export,deletion,holds,lifecycle,apps}.py`,
Jobs in `membership` (`register_daily`).

**Produces:** Auskunft „Mitgliedschaft“ (Anträge, Austritte, Tarife, Mandate mit eigener voller IBAN);
Löschen mit der Person (Anträge, wo Person bzw. E-Mail zugeordnet, Austritte, Tarifzuordnungen, Mandate);
Löschsperre „wartet (SEPA-Mandat bis TT.MM.JJJJ)“ bis 14 Monate nach `ended_on`; Jobs: unbestätigte Anträge nach
7 Tagen löschen, abgelehnte 3 Monate nach Entscheidung, angenommene auf Entscheidung reduzieren (personenbezogene
Antragsdaten leeren); `GuestSignupLog`-artige IP-Einträge nach einem Tag löschen.

- [ ] **Step 1: Tests** – Auskunft vollständig, Löschung, Sperre 14 Monate, Jobs mit Fristen, keine Restdaten.
- [ ] **Step 2–4:** rot, umsetzen, grün.

### Task 7: Demodaten, Hilfe, ADR, Betrieb, E2E + Abschluss

- [ ] **Step 1:** Demodaten (`people.demo.register`): Tarife Verein/Leichtathletik/Turnen, Kündigungsregeln (Verein
  3 Monate zum Jahresende, Turnen 1 Monat zum Quartalsende), Gläubiger-ID `DE98ZZZ09999999999` (Testwert),
  Antragsformular an, zwei offene Anträge (ein Erwachsener, ein Kind mit Elternteil), ein erklärter Austritt, Mandate
  für Demo-Mitglieder mit Test-IBANs; keine Benachrichtigungen beim Seeden; bestehende Screenshots/Specs nicht
  verschieben.
- [ ] **Step 2:** Hilfe: Kapitel „Mitgliedschaft“ (Mitglieder: beantragen, Austritt, Bankverbindung; Vereinsleitung:
  entscheiden, Austritte, Tarife, Kündigungsregeln, SEPA, Export), Ergänzungen „Datenschutz“, „Meine Daten“, „Für den
  Verein“; ADR 0022 (Begriffe, Rechte, Minderjährige, Verschlüsselung am Geheimschlüssel, Austritt ohne Freigabe,
  Fristen); `docs/betrieb.md` und Backup-Seite: deutlicher Hinweis zum Geheimschlüssel und den Bankdaten;
  ARCHITECTURE, CLAUDE.md (Apps, Regel „Mitgliedschaft“).
- [ ] **Step 3:** E2E: `membership.spec.ts` (öffentlicher Antrag mit Bestätigungslink aus dem Test-Mailverzeichnis →
  Vereinsleiter nimmt an → Einladung; Austritt unter „Ich“ mit Datum), axe für alle neuen Seiten beide Themes,
  Hilfe-Screenshots.
- [ ] **Step 4:** Prüfkette komplett grün.
