# Veranstaltungen externer Ausrichter – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Veranstaltungen tragen optional einen Ausrichter und einen Link zur Veranstaltung; Termine solcher
Veranstaltungen sind als „extern“ erkennbar, sonst bleibt alles gleich.

**Architecture:** Zwei optionale Felder an `events.Event`, über `services.EVENT_FIELDS` in Formular und
Änderungsprotokoll. Anzeige in den bestehenden Templates und im Kalender-Abo. Keine neuen Rechte, Seiten oder Menüs.

**Tech Stack:** Django 6.1, SQLite, Tailwind/DaisyUI, icalendar, Playwright mit axe.

**Spec:** `docs/superpowers/specs/2026-12-24-externe-veranstaltungen-design.md`

## Global Constraints

- Feldnamen und Texte wörtlich: `host` = „Ausrichter“ (`CharField`, `max_length=200`, `blank=True`, Hilfetext
  „Leer, wenn ihr selbst ausrichtet.“), `host_url` = „Link zur Veranstaltung“ (`URLField`, `blank=True`).
- „Extern“ heißt: `host` nicht leer. Badge `badge badge-ghost badge-sm` mit Text „extern“; nie Gelb/Gold.
- Veranstalter bleibt `department` (ADR 0008); Sichtbarkeit, Rechte, Anmeldung, Teilnehmerliste unverändert.
- Vereinsneutral: Beispiele mit fiktiven Namen („SV Nachbarstadt“), `scripts/check_neutral.py` grün.
- Oberflächentexte Deutsch, Du-Form; keine Inline-Skripte/-Styles; nach neuen Klassen `npm run css`.
- Sub-Agenten committen nicht; Prüfkette aus CLAUDE.md.

## Rulings gegenüber der Spec

- **Kopieren:** Das Portal hat keine Funktion „Veranstaltung kopieren“; der Punkt entfällt ohne Ersatz.
- **Excel-Export:** Die Exporte haben keinen Kopfbereich, Zeile 1 ist die Spaltenüberschrift. Eine zusätzliche
  Kopfzeile würde die Tabelle für den Import beim Ausrichter verschieben; der Export bleibt unverändert. Der Ausrichter
  ist ohnehin der Empfänger.

## Review Focus

- `host_url` ohne `host`: Link „Zur Veranstaltung“ erscheint, Badge „extern“ nicht.
- Ungültige URL in „Link zur Veranstaltung“: Formular zeigt Fehler am Feld, speichert nichts.
- Änderung von Ausrichter/Link erscheint im Änderungsprotokoll der Veranstaltung (wie Ort).
- Abgesagter externer Termin im Kalender-Abo: „Abgesagt:“ bleibt, Ausrichter steht trotzdem in der Beschreibung.
- Ein externer Termin bleibt für Mitglieder fremder Abteilungen unsichtbar (404), genau wie vorher.

---

### Task 1: Felder, Formular, Anzeige, Kalender-Abo

**Files:**
- Modify: `portal/events/models.py` (`Event`), neue Migration in `portal/events/migrations/`
- Modify: `portal/events/services.py` (`EVENT_FIELDS`), `portal/events/forms.py` (`EventForm.layout`)
- Modify: `portal/events/calendar.py` (`_event`)
- Modify: Templates `events/event_form.html`, `events/event_detail.html`, `events/occurrence_detail.html`,
  `events/_entry.html`, `events/event_list.html`, `events/day_plan.html`
- Test: `portal/events/tests/test_external.py` (neu)

**Interfaces:**
- Produces: `Event.host: str`, `Event.host_url: str`, Property `Event.is_external -> bool` (`bool(self.host)`).

- [ ] **Step 1: Tests schreiben** (`test_external.py`, Fabriken aus `tests/factories.py`)
  - `test_form_saves_host_and_link`: POST auf die Bearbeiten-Seite einer Abteilungsveranstaltung mit
    `host="SV Nachbarstadt"`, `host_url="https://example.org/meisterschaft"` → gespeichert; Audit-Eintrag nennt
    „Ausrichter“.
  - `test_invalid_link_rejected`: `host_url="kein-link"` → 200 mit Fehler an `host_url`, nichts gespeichert.
  - `test_detail_pages_show_host`: Veranstaltungs- und Terminseite enthalten „Ausrichter“, „SV Nachbarstadt“ und
    `href="https://example.org/meisterschaft"`.
  - `test_link_without_host`: nur `host_url` → Terminseite enthält „Zur Veranstaltung“, kein „extern“-Badge.
  - `test_lists_mark_external`: „Termine“ (Agenda), Startseite, Tagesplan und Veranstaltungsliste enthalten
    `>extern<` für die externe, nicht für eine eigene Veranstaltung.
  - `test_feed_description_names_host`: `feed_ics` eines angemeldeten Mitglieds enthält in DESCRIPTION
    „Ausrichter: SV Nachbarstadt“ und den Link; auch bei abgesagtem Termin (Summary beginnt mit „Abgesagt:“).
  - `test_external_still_hidden_for_other_department`: Mitglied einer anderen Abteilung → Terminseite 404.
- [ ] **Step 2:** `uv run pytest -q -o addopts="" portal/events/tests/test_external.py` → FAIL (Feld fehlt).
- [ ] **Step 3: Umsetzen**
  - Felder und `is_external` an `Event`; `uv run python manage.py makemigrations events`.
  - `EVENT_FIELDS` um `"host", "host_url"` direkt nach `"location_url"`; `EventForm.layout` um
    `("host", "host_url")`; `event_form.html` rendert die Zeile wie Ort/Link zum Ort.
  - Detailseiten: `<dt>Ausrichter</dt>` nach „Ort“, Wert verlinkt, wenn `host_url`; nur `host_url` → `<dt>Ausrichter</dt>`
    entfällt, stattdessen Zeile „Link“ mit Text „Zur Veranstaltung“.
  - Listen: Badge „extern“ hinter dem Titel bzw. den vorhandenen Badges.
  - `calendar._event`: vor `note` die Zeilen `Ausrichter: <host>` und `host_url` in die Beschreibung (nur gesetzte).
- [ ] **Step 4:** Test grün, dann `portal/events` komplett grün; `npm run css`.

### Task 2: Demodaten, Hilfe, E2E

**Files:**
- Modify: `portal/events/demo.py` (neue externe Veranstaltung der Leichtathletik)
- Modify: `portal/help/templates/help/chapters/veranstaltungen.html`, `termine.html`
- Modify: `e2e/pages.spec.ts` (axe auf Termin- und Veranstaltungsseite der externen Veranstaltung),
  `e2e/hilfe.spec.ts` (Screenshot der Terminseite mit Ausrichter), ggf. Referenzbilder

- [ ] **Step 1:** Demo: Veranstaltung „Kreismeisterschaft“ der Leichtathletik, `host="SV Nachbarstadt"`,
  `host_url="https://example.org/kreismeisterschaft"`, ein Termin in ca. drei Wochen mit Anmeldeschluss eine Woche
  vorher, zwei angemeldete Demo-Mitglieder der Leichtathletik. Test in `portal/people/tests` bzw. dem bestehenden
  Demo-Test: `seed_demo` erzeugt genau eine Veranstaltung mit `host`.
- [ ] **Step 2:** Hilfe: Kapitel „Veranstaltungen“ erklärt „Ausrichter“ und „Link zur Veranstaltung“ (Texte wörtlich
  aus den Templates) und dass die Meldung über den Excel-Export der Teilnehmerliste geht; Kapitel „Termine“ erklärt
  das Badge „extern“.
- [ ] **Step 3:** E2E und Hilfe-Screenshots im Container (e2e-runner), axe grün in beiden Themes.
- [ ] **Step 4:** Prüfkette aus CLAUDE.md komplett grün.
