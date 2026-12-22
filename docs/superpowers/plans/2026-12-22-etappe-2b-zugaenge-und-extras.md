# Etappe 2b – Gäste, Schnellzugang, Kalender-Abo, Anhänge, Export – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans
> to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Gäste als Personen mit öffentlichem Anmeldelink und Gast-Seite, Schnellzugang per Code und QR-Code,
Kalender-Abo, Anhänge an Veranstaltungen und Excel-Export – auf dem Fundament von Etappe 2a.

**Architecture:** Neue Module in `portal.events`: `guests.py` (Gast-Personen, Anmeldung, Gast-Seite, Löschung),
`guest_mail.py` (Mails an Gäste), `calendar.py` (iCalendar für Gäste-Mails und Abo), `quicklinks.py`, `attachments.py`,
`export.py`. Gäste sind Personen mit `RoleKind.GUEST` bezogen auf den Veranstalter; `people` erfährt über eine
Registrierung davon (kein Import von `events`).

**Tech Stack:** Django 6.1, SQLite, `icalendar`, `segno`, `openpyxl` (alle schon in `pyproject.toml`), pytest,
Playwright + axe.

**Spec:** `docs/superpowers/specs/2026-12-21-etappe-2-veranstaltungen-design.md`, Abschnitte 5.5 des Vereinsportal-
Entwurfs (`2026-12-20-vereinsportal-design.md`), 6.11, 6.12 und 7.

## Global Constraints

- Alles aus `CLAUDE.md` (Rechte über `rights.py`/`visibility.py`, 404/403, Audit mit `person_id`, `PortalAdmin`, CSP,
  DaisyUI, `layouts/page.html` mit `help_link`, Hilfe im selben PR, axe, test-first, keine Warnungen,
  Vereinsneutralität, keine Herkunftsbezüge).
- Gast = Person mit Rolle Gast (`RoleKind.GUEST`, `department` = Veranstalter, leer = Verein); **kein Benutzer**;
  persönliche Gast-Seite über einen Schlüssel.
- Gastdaten (`GuestProfile` 1:1 zur Person): Heimatverein, Notfallkontakt, bei Minderjährigen Erziehungsberechtigte
  (Freitext), Zeitpunkt der Zustimmung zum Datenschutzhinweis; Rumpfdaten an der Person; abgefragte Abteilungsfelder
  im Abteilungsprofil des Veranstalters.
- Nur bei „Gäste willkommen“ (`Event.guests_welcome`). Zielgruppen gelten für Gäste nach Alter, Geschlecht und den
  abgefragten Feldern; der Grundkreis (Mitgliedschaft) gilt für Gäste nicht. Gäste zählen zur Höchstzahl.
- Wege: (1) Übungsleiter des Termins oder Leitung tragen ein, sofort gültig, auch als Ausnahme, und dürfen dabei die
  Daten des Gastes erfassen und ändern. (2) Öffentlicher Anmeldelink je Veranstaltung, neu erzeugbar: Terminauswahl,
  Daten, Datenschutzhinweis, Double-Opt-in (Bestätigung per Knopf/POST, unbestätigt nach 24 Stunden gelöscht),
  Honeypot, höchstens 10 Anmeldungen je IP-Adresse und Stunde. Jede Link-Anmeldung legt eine **neue** Person an.
- Gast-Seite: Termine mit Status, bestätigen, absagen bis Anmeldeschluss, weitere offene Termine, eigene Daten
  ändern, freigegebene Anhänge. Alles an Gäste per Mail mit Kalenderdatei (UID je Termin und Person).
- Datenschutzhinweis für Gäste als Text am Verein (`Club.guest_privacy_text`), gepflegt unter „Verein“.
- Personen der Abteilung umfassen Gäste ihrer Veranstaltungen (`rights.department_persons`).
- Löschen: Rolle Gast endet 90 Tage nach dem letzten Termin der Person; war sie die letzte tragende Rolle, wird die
  Person gelöscht (nächtlicher Job).
- Schnellzugang: `QuickLink`, 6 Zeichen aus `23456789ABCDEFGHJKMNPQRSTUVWXYZ`, Groß-/Kleinschreibung, Leerzeichen und
  Bindestriche egal; `/q/<code>/` mit Login-Pflicht; Eingabefeld auf „Termine“; QR-Code mit `segno` als SVG/PNG über
  eigene Views mit `PORTAL_BASE_URL`. Ziel nur, wenn für den Benutzer sichtbar, sonst „Code nicht gefunden.“. Anzeigen
  dürfen Leitung (Veranstaltung) und wer den Termin leitet.
- Kalender-Abo: je Benutzer und eigener Person (selbst, vertretene), eigener Schlüssel `secrets.token_urlsafe(32)`,
  Prüfung bei jedem Abruf; Inhalt: Teilnahmen der letzten 180 Tage und kommende, abgesagte als „Abgesagt: …“,
  Favoriten ohne Teilnahme als „unter Vorbehalt“; keine Daten anderer Personen.
- Anhänge: PDF, JPG, PNG, DOCX, XLSX, ODT bis 10 MB; nur über Views mit Rechteprüfung; Schalter „Für Gäste sichtbar“;
  Pflege durch Leitung und Administration des Veranstalters; protokolliert.
- Excel-Export: Termin (wer die Teilnehmerliste sieht) und Veranstaltung mit Zeitraum (Leitung und Administration:
  Blätter „Teilnahmen“ und „Anwesenheit“); Spalten aus den Feldern des Veranstalters; im Speicher erzeugt; protokolliert.
- Auskunft (Spec 7): `services.export_person` umfasst auch Kalender-Abos (ohne Schlüssel) und Gastdaten.
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Zwei Anmeldungen mit derselben E-Mail über den öffentlichen Link:** zwei getrennte Gast-Personen, keine
   Zuordnung zu einer vorhandenen Person (auch nicht zu einem Mitglied mit dieser Adresse) – Task 2.
2. **Bestätigungslink von einem Mail-Scanner geöffnet (GET):** bestätigt nichts; erst der Knopf (POST) – Task 2.
3. **Gast-Seite nach Löschung oder neu erzeugtem Anmeldelink:** alter Gast-Schlüssel bleibt gültig, solange der Gast
   existiert; alter Anmeldelink der Veranstaltung gibt eine verständliche Seite statt 500 – Task 2.
4. **Kalender-Abo nach Ende der Vertretung (Volljährigkeit/gelöste Verknüpfung) oder deaktiviertem Benutzer:** sofort
   404 – Task 5.
5. **Upload mit falscher Endung oder über 10 MB, Dateiname mit Pfadteilen:** abgelehnt bzw. bereinigt, kein 500, keine
   Datei außerhalb des Upload-Ordners – Task 6.

---

### Task 1: Gäste als Personen – Modell, Rolle, Eintragen durch Übungsleiter/Leitung

**Files:**
- Create: `portal/events/guests.py`, `portal/events/tests/test_guests.py`, Templates `guest_form.html`, Migrationen
  (`people`: Rolle; `events`: GuestProfile, Event-Felder)
- Modify: `portal/people/models.py` (`RoleKind.GUEST = "guest"`, Label „Gast“), `portal/people/rights.py`
  (Registrierung für `department_persons`), `portal/events/models.py` (`Event.guests_welcome`, `GuestProfile`),
  `portal/events/targeting.py` (Gast-Abgleich), `portal/events/registration.py`, `portal/events/participants.py`
  (Notfallkontakt/Erziehungsberechtigte bei Gästen), Event-Formular, Termin-Seite, `admin.py`

**Interfaces:**
- Consumes: `registration.register(..., exception=True)`, `targeting.match`, `trainers.can_lead`/
  `participants.can_lead`, `rights.can_manage_events`.
- Produces:
  - `GuestProfile(person 1:1, home_club, emergency_contact, guardians, consent_at, token unique (secrets.token_urlsafe(24)),
    confirmed_at null, created_at)`; `Event.guests_welcome` (bool), `Event.guest_token` (für Task 2, leer bis erzeugt).
  - `rights.register_department_persons(provider: Callable[[Department], QuerySet[Person] | Iterable[int]])`;
    `department_persons` vereinigt die registrierten Mengen. `events` registriert „Gäste mit Teilnahme an
    Veranstaltungen der Abteilung“ in `apps.ready`.
  - `guests.is_guest(person) -> bool`; `guests.add_guest(occurrence, data: dict, by) -> Participation` (legt Person,
    Rolle Gast beim Veranstalter, GuestProfile an und trägt sofort ein – als Ausnahme erlaubt, auch nach Schluss und
    über die Höchstzahl); `guests.update_guest(person, data, by)`; `guests.can_edit_guest(user, person) -> bool`
    (Leitung des Veranstalters einer Teilnahme des Gastes oder Übungsleiter mit `can_lead` an einem seiner Termine).
  - `targeting.match` für Gäste: Grundkreis entfällt, Alter/Geschlecht/abgefragte Felder gelten; ohne „Gäste
    willkommen“ `NO`.
  - Termin-Seite: „Gast eintragen“ (nur bei `guests_welcome` und `can_lead`), Formular mit Vorname, Nachname,
    Geburtsdatum, Geschlecht, E-Mail, Telefon, Heimatverein, Notfallkontakt, Erziehungsberechtigte, Angaben der
    Veranstaltung; Zustimmung zum Datenschutzhinweis bestätigt die eintragende Person („Der Gast ist mit dem
    Datenschutzhinweis einverstanden“). Danach Mail an den Gast (Task 2 liefert den Versand; hier über einen Hook
    `guest_added`).
- [ ] **Step 1: Tests:** `test_add_guest_creates_person_role_profile_participation`; `test_add_guest_only_when_welcome`;
  `test_add_guest_rights` (Übungsleiter mit Funktion am Termin und Leitung ja, Mitglied 403, außerhalb der Sicht 404);
  `test_guest_matching_ignores_base_circle_but_age_gender_fields`; `test_guest_counts_to_capacity`;
  `test_department_persons_include_guests_of_own_events_only`; `test_trainer_may_edit_guest_core_data_not_member`;
  `test_participants_show_guest_emergency_and_guardians`; `test_audit_guest_created_updated`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Gäste als Personen eintragen`.

### Task 2: Öffentlicher Anmeldelink, Double-Opt-in, Gast-Seite, Mails an Gäste

**Files:**
- Create: `portal/events/guest_mail.py`, `portal/events/calendar.py` (Teil: einzelne Termine als ICS),
  `portal/events/tests/test_guest_signup.py`, `test_guest_page.py`, `test_guest_mail.py`, Templates
  `guest_signup.html`, `guest_signup_done.html`, `guest_link_invalid.html`, `guest_page.html`, `guest_confirm.html`,
  Mail-Templates unter `events/email/`
- Modify: `portal/club/models.py` (`Club.guest_privacy_text`), Vereins-Formular „Allgemein“, `portal/events/models.py`
  (`GuestSignupLog(ip_hash, created_at)`), `portal/events/notices.py` (Gäste per Mail statt `notify_person`),
  `guests.py`, `urls.py`, `views.py`, `apps.py` (Job), Migrationen

**Interfaces:**
- Consumes: Task 1, `portal.core.middleware.client_ip`, `notices` (Anlässe Absage/Änderung/Nachrücken/Ferien),
  `club.services.mail_sender`, `club.branding`.
- Produces:
  - `guests.signup_link(event) -> str` (erzeugt `guest_token` bei Bedarf), `guests.renew_signup_link(event, by)`.
  - URL `gaeste/anmelden/<token>/` (öffentlich, ohne Login): offene Termine (Anmeldezeitraum offen, nicht abgesagt,
    Gast passt), Daten, Angaben, Datenschutzhinweis aus `Club.guest_privacy_text` mit Pflicht-Haken, Honeypot-Feld.
    Speichern legt immer eine neue Person an, Teilnahmen mit Status „unbestätigt“ (eigener Status
    `ParticipationStatus.PENDING = "pending"`, zählt nicht zur Höchstzahl und ist nirgends sichtbar außer in der
    Gast-Seite), schickt „Bitte bestätigen“ (ohne Kalenderdatei).
  - Spam-Schutz: Honeypot gefüllt → so tun als ob, nichts speichern; `GuestSignupLog` mit SHA-256 der IP; mehr als 10
    in der letzten Stunde → Fehlermeldung, nichts speichern.
  - URL `gast/<token>/` (öffentlich): GET zeigt Seite; „Anmeldung bestätigen“ ist ein POST-Knopf → `confirmed_at`,
    Teilnahmen werden zu angemeldet/Warteliste (über `registration`), Mail „Angemeldet“ mit Kalenderdatei.
    Absagen bis Anmeldeschluss, weitere offene Termine anmelden, eigene Daten ändern (Rumpfdaten, Gastdaten,
    selbst änderbare Felder), Anhänge (Task 6).
  - `guest_mail.send(person, subject, body, *, department, ics: bytes | None = None)` – direkt per Mail an
    `person.email`, Branding des Veranstalters, Link auf die Gast-Seite in jeder Mail.
  - `calendar.guest_ics(person, occurrences) -> bytes` – `METHOD:PUBLISH`, UID `termin-<occurrence>-gast-<person>`,
    abgesagte mit `STATUS:CANCELLED`, Zeiten in UTC, Link = Gast-Seite.
  - Benachrichtigungen an Gäste (in `notices`): Absage, Änderung, Nachrücken, Ferien je Termin – per `guest_mail` mit
    aktuellem ICS des Termins; „außerhalb der Zielgruppe“ für Gäste erst nach Bestätigung.
  - Job alle 5 Minuten (`register_periodic`): unbestätigte Gäste älter als 24 Stunden löschen (Person, Profil,
    Teilnahmen, Rolle; `audit.forget_person`); `GuestSignupLog` älter als 1 Tag löschen.
  - „Gäste willkommen“ und „Anmeldelink“ (anzeigen, kopieren, neu erzeugen) auf der Veranstaltung für die Leitung.
- [ ] **Step 1: Tests:** `test_signup_creates_new_person_each_time` (Review Focus 1, auch bei Mitglieds-Mail);
  `test_signup_requires_consent_and_open_occurrence`; `test_honeypot_saves_nothing`; `test_rate_limit_ten_per_hour`;
  `test_get_on_guest_page_confirms_nothing` und `test_post_confirm_registers_and_sends_ics` (Review Focus 2);
  `test_pending_not_counted_not_visible`; `test_unconfirmed_deleted_after_24h`; `test_guest_cancel_until_deadline`;
  `test_guest_registers_further_occurrence`; `test_guest_edits_own_data`; `test_renewed_signup_link_old_token_page`
  und `test_guest_token_survives_link_renewal` (Review Focus 3); `test_guest_ics_uid_and_cancelled`;
  `test_guest_notices_cancel_change_promote_by_mail`; `test_guest_privacy_text_on_signup`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Öffentliche Anmeldung und Gast-Seite`.

### Task 3: Gäste nach 90 Tagen löschen

**Files:**
- Modify: `portal/events/guests.py`, `portal/events/apps.py`, `portal/events/services.py` (`export_person`)
- Create: `portal/events/tests/test_guest_cleanup.py`

**Interfaces:**
- Produces: `guests.cleanup(today: date | None = None) -> int` (täglich über `register_daily`): Rolle Gast endet,
  wenn der letzte Termin der Person (Teilnahme, jeder Status außer unbestätigt) mehr als 90 Tage zurückliegt bzw. es
  keinen gibt und die Rolle älter als 90 Tage ist. Hat die Person danach keine tragende Rolle mehr (keine weitere
  Rolle, keine aktive Vereins- oder Abteilungsmitgliedschaft, kein Benutzer, keine Vertretung als vertretene
  Person mit anderen Rollen), wird sie gelöscht (mit Teilnahmen, Profil, Favoriten; `audit.forget_person`).
  `export_person` umfasst zusätzlich `guest` (Gastdaten ohne Schlüssel).
- [ ] **Step 1: Tests:** `test_guest_role_ends_after_90_days`; `test_person_deleted_when_last_role`;
  `test_person_kept_when_member_or_other_role`; `test_guest_with_recent_occurrence_kept`; `test_cleanup_audit`;
  `test_export_person_contains_guest_data_without_token`.
- [ ] **Step 2–5:** wie oben; Commit `feat: Gäste nach 90 Tagen ohne Termin löschen`.

### Task 4: Schnellzugang per Code und QR-Code

**Files:**
- Create: `portal/events/quicklinks.py`, `portal/events/tests/test_quicklinks.py`, Templates `_quick_link.html`
- Modify: `models.py` (`QuickLink(code unique, event 1:1 null, occurrence 1:1 null, created_at)`, CheckConstraint
  genau ein Ziel), `urls.py`, `views.py`, `agenda.html` (Eingabefeld), Termin- und Veranstaltungsseite, `admin.py`,
  Migration

**Interfaces:**
- Produces: `quicklinks.code_for(target: Event | Occurrence) -> str` (beim ersten Anzeigen erzeugt),
  `quicklinks.normalize(raw: str) -> str`, `quicklinks.resolve(user, code) -> str | None` (URL nur bei Sichtbarkeit über
  `visibility`); URLs `q/` (Formular, `?code=`), `q/<code>/` (Login-Pflicht, Weiterleitung zum Login und zurück),
  `termine/<pk>/qr.<svg|png>`, `veranstaltungen/<pk>/qr.<svg|png>`; Veranstaltung als Ziel → `termine/?veranstaltung=<pk>`
  mit „Weitere Termine“ aufgeklappt.
- [ ] **Step 1: Tests:** `test_code_alphabet_length`, `test_normalize_case_spaces_dashes`, `test_unknown_or_invisible_code_not_found`,
  `test_login_required_then_redirect`, `test_qr_contains_base_url`, `test_qr_views_rights` (Leitung bzw. `can_lead`; sonst 403/404).
- [ ] **Step 2–5:** wie oben; Commit `feat: Schnellzugang per Code und QR-Code`.

### Task 5: Kalender-Abo

**Files:**
- Modify: `portal/events/calendar.py`, `models.py` (`CalendarFeed(user, person, token unique, created_at, last_fetched_at)`
  eindeutig je user+person; `CalendarHint(user 1:1, dismissed_at)`), `urls.py`, `views.py`, `agenda.html`
  („Weitere Aktionen“ → „Kalender abonnieren“, Hinweis), `services.export_person`, `admin.py` (Token als `secret_fields`),
  Migration
- Create: `portal/events/tests/test_calendar.py`, Template `calendar_subscribe.html`

**Interfaces:**
- Produces: `calendar.feeds_for(user) -> list[CalendarFeed]` (legt für eigene und vertretene Personen an),
  `calendar.renew(feed, by)` (protokolliert), `calendar.feed_ics(feed) -> bytes`; URL `kalender/<token>.ics` (ohne
  Login; 404 wenn Benutzer inaktiv oder Person nicht mehr eigene/vertretene); `last_fetched_at` höchstens stündlich
  schreiben. Titel: Veranstaltungsname, bei Funktion „(<Funktion>)“, bei Warteliste „(Warteliste)“, Favoriten ohne
  Teilnahme „… (unter Vorbehalt)“ mit `STATUS:TENTATIVE`/`TRANSP:TRANSPARENT`, abgesagte „Abgesagt: …“
  `STATUS:CANCELLED`; Ort, Link, Hinweis, „Abmelden bis …“; `REFRESH-INTERVAL`/`X-PUBLISHED-TTL` 1 Stunde; UID je
  Termin und Person.
- [ ] **Step 1: Tests:** `test_feed_content_and_window_180_days`, `test_feed_no_other_persons`,
  `test_feed_404_after_representation_ends_or_user_inactive` (Review Focus 4), `test_renew_keeps_other_user_feed`,
  `test_last_fetched_written_hourly`, `test_hint_dismiss`, `test_export_person_contains_feeds_without_token`.
- [ ] **Step 2–5:** wie oben; Commit `feat: Kalender-Abo für Termine`.

### Task 6: Anhänge

**Files:**
- Create: `portal/events/attachments.py`, `portal/events/tests/test_attachments.py`, Templates `_attachments.html`,
  `attachment_form.html`
- Modify: `models.py` (`EventAttachment(event, title, file, filename, size, public, uploaded_by, uploaded_at)`), Termin-,
  Veranstaltungs- und Gast-Seite, `urls.py`, `views.py`, `admin.py`, Migration

**Interfaces:**
- Produces: `attachments.ALLOWED = {".pdf", ".jpg", ".jpeg", ".png", ".docx", ".xlsx", ".odt"}`, `MAX_BYTES = 10 * 1024 * 1024`;
  `attachments.add(event, upload, title, public, by)`, `attachments.delete(attachment, by)`, `attachments.response(attachment)`
  (`FileResponse`, PDF/Bilder inline, sonst Download, `X-Content-Type-Options: nosniff`); Ablage unter
  `MEDIA_ROOT/anhaenge/<event>/<zufall>.<endung>`; Datei verschwindet mit dem Anhang (auch beim Löschen der
  Veranstaltung). Zugriff: Benutzer, die einen Termin der Veranstaltung sehen; Gäste nur `public=True` über ihren
  Gast-Schlüssel bzw. den Anmeldelink, solange „Gäste willkommen“. URLs `veranstaltungen/<pk>/anhaenge/…`,
  `extern/<token>/anhaenge/<id>/`.
- [ ] **Step 1: Tests:** `test_upload_rules_extension_and_size` (Review Focus 5), `test_filename_sanitized_and_stored_inside_media`,
  `test_access_rights_members_guests_public_only`, `test_file_removed_with_attachment_and_event`, `test_audit_upload_delete`.
- [ ] **Step 2–5:** wie oben; Commit `feat: Anhänge an Veranstaltungen`.

### Task 7: Excel-Export

**Files:**
- Create: `portal/events/export.py`, `portal/events/tests/test_export.py`, Template `event_export.html`
- Modify: `urls.py`, `views.py`, Termin- und Veranstaltungsseite („Weitere Aktionen“)

**Interfaces:**
- Produces: `export.occurrence_xlsx(occurrence) -> bytes` (Teilnehmerliste wie am Termin, Übungsleiter zuerst, Spalten:
  Name, Jahrgang, Status, Funktion, Angaben, Felder des Veranstalters, Hinweis, Notfallkontakt; Gäste mit Heimatverein);
  `export.event_xlsx(event, first: date | None, last: date | None) -> bytes` (Blatt „Teilnahmen“ eine Zeile je Teilnahme,
  Blatt „Anwesenheit“ Personen × Termine mit „x“ angemeldet, „W“ Warteliste, Summenzeile). URLs `termine/<pk>/export.xlsx`
  (`can_see_participants`), `veranstaltungen/<pk>/export/` (Formular mit Zeitraum, `can_manage_events`). Jeder Export
  wird protokolliert.
- [ ] **Step 1: Tests:** `test_occurrence_export_rights_and_columns`, `test_event_export_sheets_and_marks`,
  `test_export_audit`, `test_export_formula_injection_escaped` (Zellen, die mit `=`, `+`, `-`, `@` beginnen, als Text).
- [ ] **Step 2–5:** wie oben; Commit `feat: Excel-Export für Termine und Veranstaltungen`.

### Task 8: Demodaten, E2E, Hilfe und Doku

**Files:**
- Modify: `portal/events/demo.py` (Gäste-Veranstaltung mit Anmeldelink, ein bestätigter Gast, ein Anhang),
  `e2e/` (neu `gaeste.spec.ts`: öffentliche Anmeldung → Mail → bestätigen → Gast-Seite; Übungsleiter trägt Gast ein;
  Schnellzugang per Code; Kalender abonnieren; Anhang hochladen; Export herunterladen; `pages.spec.ts` alle neuen Seiten
  mit axe, auch die öffentlichen Gast-Seiten), Hilfe (`termine.html`: Schnellzugang, Kalender-Abo, Anhänge;
  `uebungsleiter.html`: Gast eintragen, Export; `veranstaltungen.html`: neuer Abschnitt „Gäste“ mit Anmeldelink,
  Anhänge, Export – Gäste selbst haben keinen Zugang zur Hilfe, die Gast-Seiten erklären sich selbst), `verein.html` (Datenschutzhinweis für Gäste), Screenshots, ADRs `0013-gaeste-als-personen.md`,
  `0014-schnellzugang-kalender-anhaenge-export.md`, `docs/ARCHITECTURE.md`, `docs/betrieb.md` (Uploads unter `/data/uploads/anhaenge`),
  `CLAUDE.md` (Gäste nur über `guests.py`, Mails an Gäste nur über `guest_mail.py`)
- [ ] **Step 1:** Demodaten und Seed-Test.
- [ ] **Step 2:** E2E über `e2e-runner`; Referenzbilder bei gewollten Änderungen neu.
- [ ] **Step 3:** `docs-writer`: Hilfe, ADRs, Architektur, Betrieb, CLAUDE.md-Vorschlag (Hauptsitzung übernimmt).
- [ ] **Step 4:** `npm run help:screenshots`, `check_neutral`, ganze Prüfkette.
- [ ] **Step 5:** Commit `docs: Hilfe, ADRs und Demodaten für Gäste und Extras`.

### Abschluss

- [ ] Prüfkette aus CLAUDE.md, E2E grün, Gesamtprüfung (Opus) ohne offene Critical/Important.
- [ ] Draft-PR „Etappe 2b – Gäste, Schnellzugang, Kalender-Abo, Anhänge, Export“ gegen `main`.
