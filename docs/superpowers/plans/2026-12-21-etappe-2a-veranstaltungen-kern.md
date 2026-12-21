# Etappe 2a – Veranstaltungen und Termine (Kern) – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans
> to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Neue App `portal.events` mit Veranstaltungen, Zeitplänen, Terminen, Zielgruppen, Teilnahme mit Warteliste
und Angaben, Übungsleiter-Funktionen mit Vertretungen und Stunden, Ferien und Feiertagen, „Termine“ mit Favoriten und
Benachrichtigungen – vereinsneutral, je Veranstalter (Abteilung oder Verein).

**Architecture:** Fachlogik in Modulen der App (`services.py` Termine/Teilnahme, `targeting.py` Zielgruppen,
`visibility.py` Sichtbarkeit, `trainers.py` Funktionen/Vertretungen/Stunden, `closures.py` Ferien, `notices.py`
Benachrichtigungen, `agenda.py` Seite „Termine“). Rechte mit Veranstalterbezug kommen nach `portal/people/rights.py`;
`people`, `club` und `accounts` kennen `events` nicht (Registrierungen statt Importe). Die Fachregeln sind die bewährten aus der
Spec und werden auf Personen, Veranstalter und Abteilungsfelder angewendet.

**Tech Stack:** Django 6.1, SQLite, DaisyUI/Tailwind, htmx, `icalendar` (neu, Ferien-Import), pytest, Playwright + axe.

**Spec:** `docs/superpowers/specs/2026-12-21-etappe-2-veranstaltungen-design.md` (Abschnitte 5–8; 2b-Teile 6.11/6.12
sind nicht Teil dieses Plans).

**Voraussetzung:** Der PR „Einrichtung und Mail-Versand“ ist gemergt. 2a startet auf dem Branch der Sitzung, neu
aufgesetzt auf dem aktuellen `main`.

## Global Constraints

- Alles aus `CLAUDE.md` (Deutsch/Du-Form, englische Bezeichner, Rechte nur über `rights.py` mit Bezug, 404 außerhalb
  der Sicht / 403 ohne Änderungsrecht, Audit mit `snapshot`/`diff`, `PortalAdmin` je Modell, `notify_person`,
  `register_periodic`/`register_daily`, DaisyUI-Farbrollen, `layouts/page.html`, keine Inline-Skripte, Hilfe im selben
  PR, axe für neue Seiten, test-first, keine Warnungen).
- Vereinsneutral: keine Arten, Funktionen oder Zielgruppen im Code oder in Migrationen; **keine Startwerte**.
- Begriffe: „Veranstaltung“, „Termin“, „Veranstalter“, „Funktion“ (nie „Rolle am Termin“), „Übungsleiter“ (nie
  „Team“, auch nicht im Code: `trainer`), „Stunden bestätigen“, „Meine Stunden“, „Ferien und Feiertage“, „Favorit“,
  „Zielgruppe“, „Vorgabe“/„Empfehlung“, „außerhalb der Zielgruppe“, „Warteliste“.
- Veranstalter = `department` (FK auf `club.Department`, leer = Verein) an `Event`, `EventType`, `EventFunction`,
  `TargetGroupTemplate`, `Closure`.
- Sichtbarkeit exakt nach Spec Abschnitt 5; keine Teilnahme an fremden Abteilungen; keine Liste „Alle
  Veranstaltungen“ für Mitglieder.
- Funktionen übernimmt nur, wer Übungsleiter des Veranstalters ist (Abteilung: Übungsleiter dieser Abteilung; Verein:
  Übungsleiter des Vereins und jeder Abteilung) **und** einen aktiven Benutzer mit eingerichteter Anmeldung hat.
- Ausnahmen: nur aktive Mitglieder der veranstaltenden Abteilung (Verein: aktive Vereinsmitglieder); Suche ab 3
  Zeichen, höchstens 10 Treffer, nur Name und Jahrgang.
- Teilnehmerliste: Leitung/Administration des Veranstalters, Übungsleiter des Termins ab Einteilung bis 14 Tage nach
  dem Termin.
- Termine höchstens 12 Monate im Voraus; Zeiten in `Europe/Berlin` (aware).
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Termin am Austrittstag:** `left_on` = Tag des Termins zählt noch als aktiv, der Tag danach nicht (Sichtbarkeit,
   Grundkreis, Ausnahmen) – Task 4 und 5.
2. **Zeitumstellung:** Ein Zeitplan „Sonntag 10:00“ über den letzten Sonntag im März/Oktober erzeugt 10:00 Ortszeit,
   nicht 09:00/11:00 – Task 2.
3. **Letzter Platz gleichzeitig:** Zwei Anmeldungen um den letzten Platz → einer angemeldet, einer Warteliste; die
   Höchstzahl wird nie überschritten – Task 5.
4. **Vertreter mit zwei Kindern, eines passt:** Jede Zeile zeigt ihren eigenen Status und Knopf; das nicht passende Kind
   lässt sich bei „Vorgabe“ nicht anmelden – Task 4 und 5.
5. **Abteilungsfeld deaktiviert oder Auswahlwert gelöscht, während eine Zielgruppe es nutzt:** Das Kriterium wird
   ignoriert (deaktiviert) bzw. der gelöschte Wert zählt nicht; kein Absturz – Task 3.

---

### Task 1: App-Gerüst, Rechte mit Veranstalterbezug, Arten und Funktionen

**Files:**
- Create: `portal/events/` (App: `apps.py`, `models.py`, `admin.py`, `urls.py`, `views.py`, `forms.py`,
  `services.py`, `organizers.py`, `templates/events/…`, `tests/`), Migration `0001`
- Modify: `portal/settings.py` (`INSTALLED_APPS`), `portal/urls.py`, `portal/people/rights.py`,
  `portal/people/tests/test_rights_events.py` (neu), `portal/core/navigation.py`, `scripts/check_neutral.py` (nur falls
  neue Pfade zu scannen sind)

**Interfaces:**
- Produces:
  - `rights.can_manage_events(user, department: Department | None) -> bool` – Abteilung: Abteilungsleiter oder
    -administrator dieser (aktiven) Abteilung oder Vereinsleiter/-administrator; Verein (`None`): Vereinsleiter oder
    -administrator.
  - `rights.can_configure_events(user, department: Department | None) -> bool` – Abteilung:
    Abteilungsadministrator dieser Abteilung oder Vereinsadministrator; Verein: Vereinsadministrator.
  - `rights.is_trainer_for(person: Person, department: Department | None) -> bool` – Abteilung: Rolle Übungsleiter in
    dieser Abteilung; Verein: irgendeine Rolle Übungsleiter (Verein oder Abteilung).
  - `rights.event_organizers(user) -> list[Department | None]` – Veranstalter, deren Veranstaltungen der Benutzer
    verwaltet (`None` steht für den Verein, zuerst).
  - `organizers.parse_scope(scope: str) -> Department | None` (`"verein"` → `None`, Zahl → aktive Abteilung, sonst
    404) und `organizers.scope_of(department: Department | None) -> str`; Template-Filter `organizer_name`.
  - Modelle `EventType(department, name, position, is_active)`, `EventFunction(department, name, position, is_active,
    event_types: M2M EventType blank, is_billable)`. Eindeutiger Name je Veranstalter wird im Formular geprüft (SQLite
    kennt `nulls_distinct` nicht).
  - URLs `veranstalter/<scope>/arten/` (`event_types`), `…/arten/neu/`, `…/arten/<pk>/`, `…/arten/sortieren/`,
    `veranstalter/<scope>/funktionen/` (`event_functions`) analog. Benutzte Arten/Funktionen lassen sich nur
    deaktivieren, nicht löschen.

- [ ] **Step 1: Tests** (`portal/people/tests/test_rights_events.py`, `portal/events/tests/test_catalog.py`):
  - `test_can_manage_events_matrix`: Tabelle aus Spec 6.2 – Abteilungsleiter/-admin nur eigene Abteilung, nicht
    Verein; Vereinsleiter/-admin alle Abteilungen und Verein; Übungsleiter, Mitglied: nichts.
  - `test_can_configure_events_matrix`: nur Administratoren (Abteilungsleiter und Vereinsleiter `False`).
  - `test_is_trainer_for`: Übungsleiter der Abteilung A → A `True`, B `False`, Verein `True`; Übungsleiter des Vereins
    → Verein `True`, A `False`.
  - `test_catalog_pages_rights`: Abteilungsleiter auf `event_functions` seiner Abteilung → 403, Administrator → 200,
    Abteilung außerhalb der Sicht → 404, unbekannte Abteilung → 404.
  - `test_used_function_only_deactivated`: Löschen einer benutzten Funktion → nicht möglich, Hinweis; unbenutzt →
    gelöscht; beides protokolliert.
  - `test_name_unique_per_organizer`: gleicher Name in A und B erlaubt, doppelt in A abgelehnt, doppelt beim Verein
    abgelehnt.
  - `test_no_seed_values`: nach `migrate` gibt es keine `EventType`/`EventFunction`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen. Menüpunkte: „Veranstaltungen“ (Gruppe der Verwaltung, sichtbar wenn
  `event_organizers(user)`), Arten/Funktionen erreichbar aus der Veranstaltungsliste („Weitere Aktionen“, je
  Veranstalter, nur wenn `can_configure_events`). „Benutzt“ heißt für Arten: an einer Veranstaltung; für Funktionen: an
  einer Teilnahme oder einem `ScheduleTrainer` (Task 2/6 ergänzen die Prüfung über `services.function_usage`, hier
  zunächst Veranstaltungen/Teilnahmen, sobald die Modelle existieren – bis dahin immer „unbenutzt“).
- [ ] **Step 4:** pytest grün, ruff, mypy, `makemigrations --check`.
- [ ] **Step 5:** Commit `feat: Veranstaltungen – App, Rechte je Veranstalter, Arten und Funktionen`.

### Task 2: Veranstaltungen, Zeitpläne und Termine

**Files:**
- Create: `portal/events/schedules.py`, `portal/events/tests/test_events.py`, `test_schedules.py`,
  Templates `event_list.html`, `event_form.html`, `event_detail.html`, `schedule_form.html`, `occurrence_form.html`
- Modify: `portal/events/models.py`, `services.py`, `views.py`, `urls.py`, `forms.py`, `admin.py`,
  `portal/club/services.py` (Prüfung vor dem Deaktivieren einer Abteilung als Registrierung), Migration

**Interfaces:**
- Consumes: Task 1 (`can_manage_events`, `parse_scope`, `EventType`, `EventFunction`).
- Produces:
  - `TargetMode(TextChoices)`: `REQUIRED = "required"` („Vorgabe“), `RECOMMENDED = "recommended"` („Empfehlung“).
  - `Event(department, event_type null, title, description, location, location_url, capacity null,
    trainers_count bool, target_mode, created_at)`; Felder für Angaben und Zielgruppen ergänzen Task 3/5.
  - `Schedule(event, weekday, repeat ("weeks"/"month"), interval, week_of_month (1–4, -1), start_time, end_time,
    valid_from, valid_until null, opens_hours_before null, closes_hours_before null, generated_until)`.
  - `Occurrence(event, schedule null, starts_at, ends_at, location, note, registration_opens_at,
    registration_closes_at, is_modified, cancelled_at, cancel_reason, closure_period null (Task 7), closure_exempt,
    trainer_missing_since, custom_target_groups, trainers_count null)`.
  - `schedules.schedule_dates(schedule, start: date, end: date) -> Iterator[date]`,
    `schedules.on_schedule(schedule, day) -> bool`, `schedules.generate(schedule, today=None) -> int`,
    `schedules.ensure_generated(today=None) -> None` (Horizont 12 Monate, beim Aufruf der Terminseiten),
    `schedules.regenerate(schedule) -> list[Occurrence]` (gibt die nicht ersetzbaren zurück).
  - `services.create_event(data, *, dates_mode: Literal["once","weekly","later"], once: dict | None,
    weekly: dict | None, by) -> Event` (atomar; „weekly“ je Wochentag ein Zeitplan).
  - `services.update_occurrence(occurrence, fields, by)`, `services.cancel(occurrence, by, *, reason="", notify=True)`,
    `services.cancel_range(event, first, last, by) -> int`, `services.uncancel(occurrence, by)`,
    `services.delete_event(event, by)`.
  - `services.register_occurrence_hook(name, callback)` – Haken für spätere Tasks (Absage → Benachrichtigung,
    Task 8 registriert sich). Ohne Registrierung passiert nichts.
  - Registrierung in `club.services`: `register_deactivation_check(check: Callable[[Department], list[str]])`;
    `events` meldet kommende, nicht abgesagte Termine („3 kommende Termine: …“), das Deaktivieren wird dann
    abgelehnt (Spec 6.1).
  - URLs: `veranstaltungen/` (`event_list`, Filter je Veranstalter), `veranstaltungen/neu/`,
    `veranstaltungen/<pk>/`, `…/bearbeiten/`, `…/loeschen/`, `…/zeitplaene/neu/`, `…/zeitplaene/<schedule_pk>/`,
    `…/zeitplaene/<schedule_pk>/loeschen/`, `…/termine/neu/`, `…/absagen/`, `termine/<pk>/bearbeiten/`,
    `termine/<pk>/absagen/`, `termine/<pk>/findet-statt/`.
  - Einspartenverein (Spec 6.1): Veranstalter-Auswahl nur, wenn `event_organizers(user)` mehr als einen Eintrag hat.
    Art-Feld nur, wenn der Veranstalter aktive Arten hat.

- [ ] **Step 1: Tests:**
  - `test_schedule_dates_weekly_interval`: alle 2 Wochen ab „Gültig ab“, Takt bleibt gleich bei späterem Nachlegen.
  - `test_schedule_dates_nth_and_last_weekday`: 1. Samstag, letzter Freitag im Monat.
  - `test_generate_respects_dst` (Review Focus 2): Sonntag 10:00 am 29.03.2026 und 25.10.2026 → `starts_at` in
    `Europe/Berlin` 10:00.
  - `test_horizon_twelve_months` und `test_ensure_generated_rolls`.
  - `test_regenerate_keeps_touched`: Termine mit Teilnahme, Abweichung, Absage oder bestätigten Stunden bleiben und
    werden zurückgegeben; unberührte werden neu erzeugt.
  - `test_create_event_once_weekly_later`: je Modus richtige Zeitpläne/Termine; falsche Art eines anderen
    Veranstalters → nichts gespeichert.
  - `test_manage_rights_by_organizer`: Abteilungsleiter A legt für A an, nicht für B (404) oder Verein (403);
    Vereinsleiter für alle.
  - `test_single_department_hides_organizer_choice`: eine Abteilung, Abteilungsleiter → kein Veranstalter-Feld,
    Veranstaltung gehört der Abteilung; Vereinsadministrator sieht „Verein“ und die Abteilung.
  - `test_type_field_hidden_without_types`.
  - `test_cancel_range_and_uncancel` und `test_audit_on_create_change_delete`.
  - `test_department_deactivation_blocked_by_upcoming`: Abteilung mit kommendem Termin → Deaktivieren abgelehnt,
    Termin genannt; nur vergangene/abgesagte → erlaubt.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen. Formulare und Bedienung nach Spec 6.4, JavaScript für
  das Ein-/Ausblenden der Termin-Varianten und des Rhythmus als Datei `portal/static/js/event-form.js` (ohne JS alle
  Felder sichtbar). `npm run css`.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Veranstaltungen, Zeitpläne und Termine`.

### Task 3: Zielgruppen und Vorlagen

**Files:**
- Create: `portal/events/targeting.py`, `portal/events/tests/test_targeting.py`, `test_target_group_views.py`,
  Templates `_target_groups.html`, `target_group_templates.html`, `occurrence_target_groups.html`
- Modify: `models.py`, `forms.py`, `views.py`, `urls.py`, `admin.py`, `services.py`, Migration

**Interfaces:**
- Consumes: Task 2 (`Event`, `Occurrence`), `people.models.FieldDefinition/FieldOption/FieldType/DepartmentProfile`,
  `people.services.active_members(clubwide=…, departments=…, on=…)`.
- Produces:
  - Abstraktes `Criteria`: `min_age`, `max_age` (nach Jahrgang), `genders` (JSON-Liste, leer = alle),
    `departments` (M2M `Department`, nur bei Vereinsveranstaltungen; leer = alle), `field_criteria` (JSON:
    `{"<field_id>": {"min": n|null, "max": n|null}}` für Zahl, `{"options": [option_id, …]}` für Auswahl und
    Mehrfachauswahl, `{"value": true|false}` für Ja/Nein).
  - `TargetGroup(Criteria, event, name)`, `OccurrenceTargetGroup(Criteria, occurrence, name)`,
    `TargetGroupTemplate(Criteria, department null, name, description)`.
  - `class Match(IntEnum)`: `NO = 0`, `MAYBE = 1`, `YES = 2`.
  - `targeting.in_base_circle(occurrence, person, ctx) -> bool` – Abteilung: aktives Mitglied der veranstaltenden
    Abteilung am Tag des Termins; Verein: aktives Vereinsmitglied am Tag des Termins.
  - `targeting.target_groups(occurrence) -> list[Criteria]` (eigene des Termins, sonst die der Veranstaltung).
  - `targeting.match(occurrence, person, ctx: MatchContext | None = None) -> Match`.
  - `targeting.MatchContext.build(persons: Iterable[Person], occurrences: Iterable[Occurrence]) -> MatchContext` –
    lädt Mitgliedschaften, Abteilungsprofile, Felder und Optionen vorab (feste Zahl Abfragen, unabhängig von der Zahl
    der Personen/Termine).
  - `targeting.matching_persons(occurrence) -> list[tuple[Person, Match]]` (für die Leitung: „Wer passt?“).
  - `services.customize_target_groups(occurrence, by)`, `services.reset_target_groups(occurrence, by)`,
    `services.save_as_template(group, name, by)`, `services.apply_template(event, template, by)` (kopiert).
  - Formularfelder je Veranstalter: nutzbar sind nur aktive Felder der veranstaltenden Abteilung mit Art Zahl,
    Auswahl, Mehrfachauswahl, Ja/Nein; bei Vereinsveranstaltungen keine Felder, dafür `departments`.

- [ ] **Step 1: Tests:**
  - `test_age_by_birth_year`: Jahrgang 2016, Termin 2026 → Alter 10, egal ob vor/nach Geburtstag.
  - `test_and_within_or_between_groups`.
  - `test_no_groups_means_base_circle`: Mitglied der Abteilung `YES`, Nichtmitglied `NO`, Mitglied einer anderen
    Abteilung `NO`.
  - `test_base_circle_on_occurrence_day` (Review Focus 1): `left_on` = Termintag → `YES`, Termin am Folgetag → `NO`;
    Eintritt erst nach dem Termin → `NO`.
  - `test_club_event_base_circle_and_departments`: Vereinsveranstaltung, alle Vereinsmitglieder; Zielgruppe mit
    `departments=[A]` → nur Mitglieder von A.
  - `test_field_number_range`, `test_field_choice_any`, `test_field_multi_choice_any`, `test_field_boolean`.
  - `test_missing_value_is_maybe` und `test_missing_birth_date_with_age_is_maybe`.
  - `test_inactive_field_ignored` und `test_deleted_option_does_not_count` (Review Focus 5).
  - `test_field_of_other_department_rejected`: Formular lässt nur Felder des Veranstalters zu.
  - `test_occurrence_groups_override_and_reset`.
  - `test_template_copy_is_independent`.
  - `test_match_context_query_count`: `django_assert_max_num_queries` für 50 Personen × 20 Termine konstant.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen. Vorlagen-Seite `veranstalter/<scope>/zielgruppen/` nur `can_configure_events`;
  Zielgruppen der Veranstaltung und des Termins pflegen `can_manage_events`.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Zielgruppen mit Abteilungsfeldern und Vorlagen`.

### Task 4: Sichtbarkeit, „Termine“ und Favoriten

**Files:**
- Create: `portal/events/visibility.py`, `portal/events/agenda.py`, `portal/events/tests/test_visibility.py`,
  `test_agenda.py`, `test_favorites.py`, Templates `agenda.html`, `_entry.html`, `occurrence_detail.html`,
  `_favorite.html`
- Modify: `models.py` (`EventFavorite`), `views.py`, `urls.py`, `admin.py`, `portal/core/navigation.py`,
  `portal/templates/core/home.html` bzw. `portal/core/views.py` (nächste Termine), Migration

**Interfaces:**
- Consumes: Task 1–3.
- Produces:
  - `visibility.own_persons(user) -> list[Person]` (eigene Person und vertretene Personen).
  - `visibility.visible_occurrences(user) -> QuerySet[Occurrence]` – exakt Spec Abschnitt 5 (Bedingungen 1–4 für
    eigene Personen, dazu Leitung/Administration), als eine Abfrage mit `Exists`-Unterabfragen auf das Datum des
    Termins (`TruncDate("starts_at")` in Ortszeit).
  - `visibility.can_view_occurrence(user, occurrence) -> bool`; Views nutzen `get_visible_occurrence(request, pk)`
    (404 außerhalb).
  - `EventFavorite(person, event, created_at)`, eindeutig; `agenda.set_favorite(person, event, on: bool, by)` (nur
    für eigene Personen und sichtbare Veranstaltungen, sonst 404; kein Audit).
  - `agenda.AgendaFilter(mine: bool = True, favorites: bool = False, department: int | None, event: int | None)`,
    `agenda.agenda(user, flt) -> Agenda` mit `entries` (jeder Termin einmal; je eigener Person eine Zeile mit Match,
    Status, Funktion, Favorit, möglicher Aktion) und `more` (sichtbar, aber nicht passend/beteiligt/favorisiert →
    „Weitere Termine“).
  - `agenda.next_entries(user, count=3) -> list[AgendaEntry]` für die Startseite.
  - URLs: `termine/` (`agenda`), `termine/<pk>/` (`occurrence_detail`), `termine/<pk>/favorit/<person_pk>/` (POST).
  - Menüpunkt „Termine“ für alle mit eigener Person.

- [ ] **Step 1: Tests:**
  - `test_member_sees_own_department_only`: Mitglied von A sieht Termine von A und vom Verein, nicht von B.
  - `test_left_member_day_boundary` (Review Focus 1).
  - `test_representative_sees_child_department`.
  - `test_trainer_sees_all_of_organizer` und `test_club_event_visible_to_all_trainers`.
  - `test_participation_keeps_visible`: ausgetretene Person mit Teilnahme sieht diesen Termin weiter.
  - `test_managers_see_their_departments`.
  - `test_outside_view_is_404`: `occurrence_detail` eines Termins von B für Mitglied von A → 404.
  - `test_agenda_one_entry_per_occurrence_rows_per_person` (Review Focus 4: zwei Kinder, eines passt).
  - `test_agenda_filters_mine_favorites_department`.
  - `test_favorite_shows_in_mine_without_match`, `test_favorite_only_visible_events`,
    `test_favorite_no_audit`.
  - `test_department_filter_only_with_two_organizers`.
  - `test_agenda_query_count` (konstant für 30 Termine × 3 Personen).
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Termine mit Sichtbarkeit je Abteilung und Favoriten`.

### Task 5: Anmeldung, Warteliste, Angaben, Ausnahmen, Teilnehmerliste

**Files:**
- Create: `portal/events/registration.py`, `portal/events/participants.py`,
  `portal/events/tests/test_registration.py`, `test_answers.py`, `test_exceptions.py`, `test_participants.py`,
  Templates `register.html`, `_participants.html`, `participant_add.html`, `event_questions.html`
- Modify: `models.py` (`Participation`, `ParticipationStatus`, `EventQuestion`, `Event.registration_fields`),
  `views.py`, `urls.py`, `forms.py`, `admin.py`, `agenda.py` (Aktionen), Migration

**Interfaces:**
- Consumes: Task 2–4, `people.fields.clean_value`, `people.fields.set_values`, `people.services.recipients`.
- Produces:
  - `ParticipationStatus`: `REGISTERED = "registered"` („angemeldet“), `WAITLIST = "waitlist"` („Warteliste“),
    `CANCELLED = "cancelled"` („abgemeldet“).
  - `Participation(occurrence, person, function null (Task 6), status, registered_by, exception_by null,
    off_target, answers JSON, note, confirmed_at, confirmed_by, minutes, created_at, updated_at)`, eindeutig je
    `(occurrence, person)`.
  - `Event.registration_fields` (M2M `FieldDefinition`, nur Felder der veranstaltenden Abteilung) und
    `EventQuestion(event, label, type (people.FieldType), options JSON-Liste von Texten, required, position)`.
    Antworten: `answers = {"f<field_id>": wert, "q<question_id>": wert}`.
  - `registration.window(occurrence, now=None) -> Literal["not_yet","open","closed"]`.
  - `registration.check_register(occurrence, person, by, *, exception=False) -> None` (wirft
    `RegistrationError` mit Text für die Oberfläche).
  - `registration.register(occurrence, person, by, *, answers: dict, exception=False) -> Participation` – in einer
    Transaktion; Platzzählung nach dem Schreiben erneut prüfen (Review Focus 3); voll → Warteliste.
  - `registration.unregister(participation, by, *, force=False)`, `registration.promote(occurrence) ->
    list[Participation]` (Hook `promoted` für Task 8).
  - `registration.answers_form(event, person) -> forms.Form` (vorbelegt aus Profil bzw. letzter Antwort);
    Pflichtangaben bei Ausnahmen optional; Abteilungsfelder werden ins Profil übernommen, wenn `self_editable`.
  - `registration.exception_candidates(occurrence, query, by) -> list[Person]` (Spec: 3 Zeichen, 10 Treffer, nur
    Grundkreis ohne Zielgruppe, ohne bereits Eingetragene).
  - `participants.can_see_participants(user, occurrence, now=None) -> bool` und
    `participants.participants(occurrence) -> list[Participant]` (Name, Jahrgang, Status, Funktion, Antworten,
    Kriterien-Felder des Veranstalters, Hinweis, Notfallkontakt: Telefon der Person und Name, Telefon bzw. E-Mail
    ihrer Vertreter).
  - URLs: `termine/<pk>/anmelden/<person_pk>/`, `termine/<pk>/abmelden/<person_pk>/`, `termine/<pk>/teilnehmer/`
    (Ausnahme eintragen, Suche per htmx), `veranstaltungen/<pk>/angaben/`.

- [ ] **Step 1: Tests:**
  - `test_register_only_own_persons`: fremde Person → 404.
  - `test_required_mode_blocks_non_matching` und `test_recommended_sets_off_target`.
  - `test_window_relative_and_fixed`.
  - `test_capacity_and_waitlist_and_promote` und `test_last_place_race` (Review Focus 3: zweite Anmeldung nach
    voller Zählung landet auf der Warteliste; mit `trainers_count` zählen Übungsleiter mit).
  - `test_unregister_until_deadline` und `test_leader_can_force`.
  - `test_answers_required_and_saved`, `test_field_answer_written_to_profile_if_self_editable`,
    `test_field_answer_not_written_if_not_self_editable`, `test_question_types` (Text, Zahl, Auswahl,
    Mehrfachauswahl, Ja/Nein), `test_exception_may_skip_required`.
  - `test_registration_fields_only_from_organizer`.
  - `test_exception_candidates_rules`: 2 Zeichen → leer; nur aktive Mitglieder der Abteilung am Termintag; Verein →
    aktive Vereinsmitglieder; max. 10; nur Name und Jahrgang im Template.
  - `test_participants_visibility_window`: Übungsleiter des Termins bis 14 Tage danach, am 15. Tag 403; Leitung
    immer; Mitglied 403 (Termin sichtbar) bzw. 404 (nicht sichtbar).
  - `test_participants_emergency_contact` und `test_audit_on_exception_and_forced_unregister`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Anmeldung mit Warteliste, Angaben und Teilnehmerliste`.

### Task 6: Übungsleiter – Funktionen, Vertretungen, Stunden

**Files:**
- Create: `portal/events/trainers.py`, `portal/events/tests/test_trainers.py`, `test_substitution.py`,
  `test_hours.py`, Templates `_trainers.html`, `hand_over.html`, `withdraw_confirm.html`, `hours.html`
  („Meine Stunden“), `day_plan.html` („Tagesplan“)
- Modify: `models.py` (`ScheduleTrainer`, `Participation.function` aktiv nutzen), `views.py`, `urls.py`,
  `schedules.py` (Übungsleiter des Zeitplans auf neue Termine übertragen), `services.py` (`function_usage`),
  `portal/core/navigation.py`, Migration

**Interfaces:**
- Consumes: Task 1 (`is_trainer_for`, `EventFunction`), Task 2, Task 5 (`Participation`),
  `portal.accounts.services.has_login_method(user)`.
- Produces:
  - `ScheduleTrainer(schedule, person, function)`.
  - `trainers.can_take_function(person, function, event) -> bool` – Funktion aktiv und vom Veranstalter der
    Veranstaltung, für ihre Art angeboten (`event_types` leer oder enthält die Art), Person `is_trainer_for`
    Veranstalter und hat einen aktiven Benutzer mit `has_login_method`.
  - `trainers.function_unavailable(person, function, event) -> str | None` (Begründung für die Oberfläche).
  - `trainers.set_function(occurrence, person, function, by) -> Participation` (angemeldete Person wird
    umgestellt, frei gewordener Platz → `promote`), `trainers.remove_function(participation, by)`.
  - `trainers.can_lead(user, occurrence) -> bool` (eigene Person mit Funktion am Termin, oder `can_manage_events`).
  - `trainers.can_add_occurrence(user, event, today=None) -> bool` (Leitung oder fest eingeteilt in laufendem
    Zeitplan).
  - `trainers.hand_over(participation, to_person, by)`, `trainers.substitute(participation, person, by)`,
    `trainers.withdraw(participation, by)`, `trainers.leaves_without_billable(participation) -> bool`,
    `trainers.cancel_after(occurrence, by)` („Hat nicht stattgefunden“).
  - `trainers.confirm(participation, minutes, by)`, `trainers.unconfirm(participation, by)`,
    `trainers.adjust_minutes(participation, minutes, by)` – erlaubt der Person selbst und ihren Vertretern; nur für
    abrechnungsrelevante Funktionen nach Beginn.
  - `trainers.register_lock(check: Callable[[Participation], str | None])`, `trainers.locked_reason(p) -> str | None`
    – gesperrte Teilnahmen lehnen Änderungen an Funktion, Zeit und Stunden ab.
  - `trainers.open_confirmations(user) -> list[Participation]`, `trainers.hours(user, month) -> list[Participation]`.
  - `trainers.day_plan(user, day) -> list[Occurrence]` – „Tagesplan“: Termine des Tages bei Veranstaltern, für die
    die eigene Person Übungsleiter ist, mit den Aktionen wie am Termin (übernimmt den bisherigen „Trainingstausch“
    vereinsneutral, ohne feste Art).
  - Markierung: Funktionen von Personen ohne aktiven Benutzer erscheinen in der Liste der Übungsleiter mit Badge
    „ohne Zugang“ (nur für Leitung sichtbar).
  - URLs: `termine/<pk>/uebungsleiter/` (eintragen/einteilen), `termine/<pk>/uebungsleiter/<participation_pk>/
    uebertragen|vertreten|austragen/`, `termine/<pk>/stunden/` (bestätigen, anpassen, zurücknehmen),
    `veranstaltungen/<pk>/zeitplaene/<schedule_pk>/uebungsleiter/`, `stunden/` (`my_hours`), `tagesplan/`.

- [ ] **Step 1: Tests:**
  - `test_can_take_function_rules`: Übungsleiter A an Veranstaltung A `True`; an B `False`; Vereinsveranstaltung
    `True`; ohne Benutzer `False`; deaktivierter Benutzer `False`; Benutzer ohne eingerichtete Anmeldung `False`;
    Funktion anderer Art `False`; Funktion eines anderen Veranstalters `False`.
  - `test_no_functions_hint`: Veranstalter ohne Funktionen → Abschnitt zeigt für Administratoren Link auf
    `event_functions`, für Leiter „Wende dich an die Administration“.
  - `test_set_function_switches_registration_and_promotes`.
  - `test_hand_over_substitute_withdraw_rights` (nur eigene Zeile oder Leitung; andere Übungsleiter nur vertreten).
  - `test_last_billable_withdraw_marks_missing_and_notifies`.
  - `test_confirm_by_self_or_representative_only`: Leitung → 403; Vertreter eines Kindes → erlaubt.
  - `test_unconfirm_and_adjust_respect_lock`.
  - `test_schedule_trainer_applied_to_new_occurrences_and_future_on_change`.
  - `test_can_add_occurrence`.
  - `test_deactivated_user_marked_for_leaders`.
  - `test_day_plan_only_own_organizers`.
  - `test_audit_on_all_changes`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen. Menüpunkte „Meine Stunden“ und „Tagesplan“ für Personen mit Rolle Übungsleiter.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Übungsleiter-Funktionen, Vertretungen und Stunden`.

### Task 7: Ferien und Feiertage

**Files:**
- Create: `portal/events/closures.py`, `portal/events/tests/test_closures.py`, `portal/events/tests/fixtures/*.ics`
  (selbst erstellte Beispieldateien, keine echten Exporte), Templates `closure_list.html`, `closure_import.html`
- Modify: `models.py` (`Closure(department null, name)`, `ClosurePeriod(closure, name, first, last, uid)`,
  `Schedule.closures`), `forms.py` (Zeitplan: „Fällt aus in“ mit Einträgen des Vereins und der eigenen Abteilung),
  `schedules.py`, `views.py`, `urls.py`, `admin.py`, `pyproject.toml`/`uv.lock` (`icalendar`), Migration

**Interfaces:**
- Consumes: Task 2 (`cancel`, `uncancel`, `generate`).
- Produces:
  - `closures.parse(data: bytes) -> list[Row]`, `closures.preview(department, rows) -> Preview`,
    `closures.import_rows(department, rows, by) -> int`, `closures.add_period(department, closure_name, name, first,
    last, by)`, `closures.delete_periods(periods, by)`, `closures.delete_closure(closure, by)`,
    `closures.set_schedule_closures(schedule, closures, by)`, `closures.sync(schedules=None, by=None)`,
    `closures.exempt(occurrence, by)`.
  - Erkennung: Name enthält „ferien“ (ohne Groß-/Kleinschreibung) → Eintrag je Ferienart (Jahr und Bundesland aus dem
    Namen entfernt, Zeitraum behält das Jahr); alles andere → Eintrag „Feiertage“. Ganztägige Enden exklusiv →
    letzter Tag gespeichert. Doppeltes an UID, sonst am Zeitraum.
  - URLs `veranstalter/<scope>/ferien-und-feiertage/` (+ `import/`, Löschen), Recht `can_manage_events(department)`.
  - Hook `closures_changed(cancelled, restored, by)` für Task 8.

- [ ] **Step 1: Tests:** `test_parse_ferien_and_feiertage`, `test_all_day_end_exclusive`,
  `test_duplicate_by_uid_then_range`, `test_sync_cancels_and_restores`, `test_manual_cancel_untouched`,
  `test_exempt_not_recancelled`, `test_schedule_offers_club_and_own_department_closures_only`,
  `test_rights_per_organizer`, `test_audit_import_and_sync`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** pytest, ruff, mypy, Migrationen.
- [ ] **Step 5:** Commit `feat: Ferien und Feiertage je Veranstalter`.

### Task 8: Benachrichtigungen

**Files:**
- Create: `portal/events/notices.py`, `portal/events/tests/test_notices.py`
- Modify: `portal/events/apps.py` (Hooks und Jobs registrieren), Templates für Mails falls nötig

**Interfaces:**
- Consumes: Hooks aus Task 2 (Absage, Änderung), 5 (`promoted`, `off_target`), 6 (Übergabe, Übungsleiter fehlt),
  7 (`closures_changed`); `notify_person(person, key, title, body, url, *, department)`;
  `register_periodic`, `register_daily`; `notifications.services.register_action`.
- Produces: Anlässe mit Schlüssel `<anlass>:<termin>[:<zeitstempel>]` je Person:
  - sofort: Absage, Änderung (Zeit/Ort), Nachrücken, Übergabe/Vertretung (an Betroffene, die nicht selbst gehandelt
    haben), außerhalb der Zielgruppe (an Übungsleiter des Termins, sonst Leitung des Veranstalters), Übungsleiter fehlt
    (an Leitung des Veranstalters), Ferien gebündelt je Empfänger und Eintrag („Herbstferien: 3 Termine fallen aus“).
  - Jobs: „Anmeldung offen“ und Erinnerung vor Anmeldeschluss (nur Einzeltermine; an passende Personen und Favoriten,
    die sich selbst anmelden dürfen), „Stunden bestätigen“ nach dem Termin, Übungsleiter fehlt zwei Tage vorher (je
    Termin einmal).
  - Aktionen in der Push-Benachrichtigung: anmelden, abmelden, Stunden bestätigen (`register_action`).
  - `department=event.department` bei jedem `notify_person` (Branding des Veranstalters).

- [ ] **Step 1: Tests:** je Anlass Empfänger, Schlüssel (kein Doppelversand), Branding-Abteilung; Ferien gebündelt;
  „Anmeldung offen“ nur Einzeltermine und Favoriten nur bei erlaubter Selbstanmeldung; Jobs idempotent; Aktionen prüfen
  Rechte erneut.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** pytest, ruff, mypy.
- [ ] **Step 5:** Commit `feat: Benachrichtigungen zu Terminen`.

### Task 9: Demodaten, E2E, Hilfe und Doku

**Files:**
- Modify: `portal/people/management/commands/seed_demo.py` (Arten, Funktionen, Veranstaltungen beider Abteilungen und
  des Vereins, Zeitpläne, Teilnahmen, bestätigte Stunden, Ferien), `portal/people/tests/test_seed_demo.py`,
  `e2e/*.spec.ts` (neu: `termine.spec.ts`, `uebungsleiter.spec.ts`, `veranstaltungen.spec.ts`; `pages.spec.ts` um alle
  neuen Seiten mit axe), `e2e/helpers.ts`, `portal/help/chapters.py`, `portal/help/templates/help/chapters/`
  (`termine.html`, `uebungsleiter.html`, `veranstaltungen.html`), Hilfe-Screenshots, `docs/adr/0008-…` bis `0012-…`,
  `docs/adr/README.md`, `docs/ARCHITECTURE.md`, `docs/betrieb.md` (nur falls betroffen), `CLAUDE.md` (App
  `portal.events` und Regeln zu Veranstaltungen), `README.md`

- [ ] **Step 1:** `seed_demo` erweitern; Test prüft Anzahl und dass ein zweiter Lauf nichts ändert.
- [ ] **Step 2:** E2E (über `e2e-runner`): Mitglied meldet sich an und ab, Warteliste rückt nach; Vertreter meldet ein
  Kind an; Übungsleiter trägt sich ein, überträgt, bestätigt Stunden; Leitung legt eine wiederkehrende Veranstaltung an,
  sagt einen Termin ab, importiert Ferien; Favorit setzen. Alle neuen Seiten mit axe; Referenzbilder bei gewollten
  Änderungen neu.
- [ ] **Step 3:** `docs-writer`: Hilfe-Kapitel (Texte wörtlich aus den Templates), ADRs mit den Entscheidungen
  0008 Veranstalter, Sichtbarkeit und keine Teilnahme an fremden Abteilungen; 0009 Zielgruppen mit Abteilungsfeldern
  (Grundkreis, Kriterienarten, „vielleicht passend“); 0010 Funktionen statt Rollen am Termin, Zugang Pflicht,
  Stunden nur durch Person/Vertreter; 0011 Angaben bei der Anmeldung (Abteilungsfelder und eigene Fragen); 0012
  Favoriten statt Folgen. Architektur und CLAUDE.md nachziehen.
- [ ] **Step 4:** `npm run help:screenshots`, `check_neutral`, ganze Prüfkette.
- [ ] **Step 5:** Commit `docs: Hilfe, ADRs und Demodaten für Veranstaltungen` (E2E-Dateien im selben Commit als
  `test:`-Anteil ist zulässig; ein Commit genügt).

### Abschluss

- [ ] Prüfkette aus CLAUDE.md, E2E grün, Gesamtprüfung (Opus) ohne offene Critical/Important.
- [ ] Draft-PR „Etappe 2a – Veranstaltungen und Termine“ gegen `main`; offene Kleinigkeiten in der Beschreibung.
