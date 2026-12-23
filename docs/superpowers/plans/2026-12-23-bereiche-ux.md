# Bereiche (neues Bedienkonzept) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Navigation nach Bereichen (Ich mit Familie, Abteilung bei Amt, Verein): Umschalter, Menü und Seitenkopf je
Bereich, jede Verwaltungsseite gehört zu genau einem Bereich, Familienansicht in „Ich“, Startseite mit „Zu tun“.

**Architecture:** Der Bereich einer Seite ergibt sich aus der Adresse. Verwaltungsseiten tragen ihn schon heute als
Veranstalter-Segment `<scope>` (`verein` oder Abteilungs-ID, `portal/events/organizers.py`); Seiten ohne Segment
(Personenliste, Veranstaltungsliste, Nachweise prüfen, Einstellungen) bekommen es, alte Adressen leiten weiter. Neues
Modul `portal/core/areas.py` bestimmt die Bereiche eines Benutzers, den aktuellen Bereich und dessen Menü und ersetzt
`portal/core/navigation.py`. „Zu tun“ sammelt Aufgaben über eine Registrierung, an die sich die Fach-Apps hängen.

**Tech Stack:** Django 6.1, Tailwind/DaisyUI, htmx, pytest, Playwright+axe.

**Spec:** `docs/superpowers/specs/2026-12-23-bereiche-ux-design.md` (bindend).

**Aufteilung:** Teil A (Tasks 1–4, eigener PR „Bereiche – Rahmen und Verwaltung“) und Teil B (Tasks 5–7, PR „Bereiche –
Familie und Zu tun“). Jeder Teil mit Gesamtprüfung, Prüfkette, E2E und Hilfe vor dem PR.

## Global Constraints

- Alles aus `CLAUDE.md` (Rechte nur über `people.rights`, 404/403, keine neuen Rechte; CSP, DaisyUI, Hinweise nie
  gelb, eine Hauptaktion, „Weitere Aktionen“; Hilfe im selben PR; axe für geänderte Seiten; test-first;
  Vereinsneutralität; keine Herkunftsbezüge; Du-Form; Begriffe).
- **Kein Sammelbegriff in der Oberfläche**: kein „Bereich“, „Profil“, „Modus“ in Templates; Umschalter zeigt Namen mit
  Symbol (Ich · Abteilungsname · Verein). In Hilfe und Doku: „Bereich“.
- **Bereiche** (Spec 5.1): Ich (eigene Person oder vertretene Person vorhanden); Abteilung nur mit Rolle
  Abteilungsleiter oder Abteilungsadministrator dieser aktiven Abteilung – auch für Vereinsleiter; Verein für
  Vereinsleiter/-administrator. Ohne Amt kein Umschalter und kein Wort „Ich“.
- Bereich in der Adresse über das vorhandene Veranstalter-Segment (`verein` bzw. Abteilungs-ID). Ein Abteilungssegment
  ohne Amt dort: Vereinsleitung → Weiterleitung auf dieselbe Seite mit `verein` und Filter `abteilung=<id>`; alle
  anderen → 404 (bzw. bisheriges Verhalten der Seite, wenn das Recht über eine andere Rolle besteht: nicht strenger als
  heute).
- Seitenkopf außerhalb von „Ich“: „<Bereich> · <Titel>“; Veranstalter-Wechsler in Seitenköpfen entfallen.
- Im Verein: Listen (Personen, Veranstaltungen, Abrechnungen, Nachweise) mit Verein und allen Abteilungen, Filter
  „Abteilung“ (Standard alle), Etikett je Zeile (`badge-ghost`). Neu anlegen im Verein gilt für den Verein, außer die
  Abteilung wird im Formular gewählt (nur wo das Formular heute einen Veranstalter kennt).
- Im Abteilungsbereich nur Abteilungsaktionen; Vereinsaktionen (Mitgliedschaften, Person löschen, Auskunft,
  Rumpfdaten, CSV-Import) nur im Verein.
- Alte Adressen bleiben erreichbar (301/302 auf die neuen), damit Links aus Mails und Lesezeichen weiter gehen.
- Ein Commit je Aufgabe, Fix-Runden als `--fixup` + autosquash.

## Review Focus

1. **Vereinsleiter ohne Amt in Turnen öffnet einen alten Mail-Link auf Abrechnungen von Turnen:** landet bei
   „Verein · Abrechnungen“ gefiltert auf Turnen – Task 3 (`test_club_manager_redirected_to_club_filter`).
2. **Abteilungsadministrator in zwei Abteilungen:** Umschalter zeigt Ich, beide Abteilungen; „Abrechnungen“ fehlt
   (Administratoren geben nicht frei) – Task 1 (`test_admin_areas_without_approval`).
3. **Elternteil ohne Mitgliedschaft mit zwei Kindern:** kein Umschalter, Menü Termine/Daten, Leiste „Alle · Mia ·
   Ben“ ohne „Ich“ – Tasks 1 und 5 (`test_parent_without_membership_menu`, `test_family_bar_without_self`).
4. **Deaktivierte Abteilung, in der jemand noch Abteilungsleiter ist:** kein Bereich, alte Adresse 404 – Task 1
   (`test_inactive_department_no_area`).
5. **Aufgabe „Abrechnungen freigeben“ für eine Abteilung, die jemand über die Vereinsrolle sieht:** Link führt in den
   Verein mit Filter – Task 6 (`test_todo_links_into_right_area`).

---

## Teil A – Rahmen und Verwaltung

### Task 1: Bereiche und Menü je Bereich

**Files:** Create `portal/core/areas.py`, `portal/core/tests/test_areas.py`; Modify `portal/core/navigation.py`
(auf `areas` umstellen oder ersetzen), `portal/core/templatetags/navigation.py`, `portal/core/context_processors.py`
(oder vorhandener Ort der Menü-Kontextvariablen), `portal/core/tests/test_navigation.py`.

**Interfaces:**
- `Area(kind: Literal["personal","department","club"], department: Department | None, label: str, icon: str,
  scope: str | None)`; `areas_for(user) -> list[Area]` (feste Abfragezahl, Reihenfolge Ich, Abteilungen sortiert,
  Verein); `current_area(request) -> Area` (aus `resolver_match.kwargs["scope"]` bzw. Zuordnung URL-Name → Bereich,
  sonst Ich); `menu(area, user) -> list[Item]` (Punkte nach Spec 5.3/5.4, nur mit Recht; Item wie heute).
- Kontext: `areas`, `current_area`, `area_menu`.

- [ ] Tests: `test_member_has_only_personal_area`, `test_parent_without_membership_menu`,
  `test_department_head_areas`, `test_admin_areas_without_approval`, `test_club_manager_department_only_with_role`,
  `test_inactive_department_no_area`, `test_menu_items_follow_rights`, `test_areas_query_count`.
- [ ] FAIL, umsetzen, grün. Commit `feat: Bereiche und Menü je Bereich`.

### Task 2: Rahmen mit Umschalter und Seitenkopf

**Files:** `portal/templates/partials/sidebar.html`, Kopf/Schublade am Handy in `base.html`/`layouts/page.html`,
neues `partials/area_switcher.html`, `layouts/page.html` (Präfix „<Bereich> · “ im Titel, `<title>` ebenso),
Entfernen der Veranstalter-Wechsler aus Seitenköpfen (billing, compliance, events Verwaltungsseiten), `npm run css`,
Tests der Templates, `e2e/pages.spec.ts`, Referenzbilder `visual.spec.ts` (gewollt neu).

- Umschalter als DaisyUI-`dropdown` (Desktop oben in der Seitenleiste; Handy im Kopf), Tastatur und Screenreader
  (Liste mit `aria-current`), ohne Inline-Skript.

- [ ] Tests: `test_no_switcher_without_office`, `test_switcher_lists_areas`, `test_page_title_prefixed`,
  `test_no_organizer_switcher_in_headers`.
- [ ] FAIL, umsetzen, grün; E2E/axe hell und dunkel, Desktop und Handy. Commit `feat: Umschalter und Seitenkopf je Bereich`.

### Task 3: Verwaltungsseiten mit Bereich in der Adresse

**Files:** `portal/people/urls.py`/`views.py` (Personenliste `personen/<scope>/`, Abteilung: Personen mit Bezug;
Verein: alle mit Filter und Etikett; Vereinsaktionen nur bei `verein`), `portal/events` (Veranstaltungsliste
`veranstalter/<scope>/veranstaltungen/`), `portal/compliance` (Nachweise prüfen `nachweise/pruefen/<scope>/`),
`portal/club` (Einstellungen der Abteilung unter dem Bereich, Vereinseinstellungen unter `verein`), Start-Weiterleitungen
(`billing_rates_start`, `billing_claims_start`, `compliance_start`, `compliance_overview_start`) auf den aktuellen bzw.
ersten Bereich, alte Adressen leiten weiter, gemeinsame Hilfe `portal/core/areas.py: require_area(request, scope)`
(Weiterleitung Vereinsleitung → `verein?abteilung=`), Tests je App.

- [ ] Tests: `test_old_urls_redirect`, `test_club_manager_redirected_to_club_filter`,
  `test_department_scope_shows_department_only`, `test_club_actions_only_in_club_area`, Rechte-Tests der bestehenden
  Seiten bleiben grün (nicht abschwächen).
- [ ] FAIL, umsetzen, grün. Commit `feat: Verwaltungsseiten je Bereich`.

### Task 4: Vereinsbereich mit allen Abteilungen

**Files:** Listen im Verein (Personen, Veranstaltungen, Abrechnungen, Nachweise-Übersicht und Prüfen) zeigen Verein
und alle Abteilungen mit Filter „Abteilung“ und Etikett; bestehende Services liefern je Veranstalter, die Vereinsansicht
fasst zusammen (feste Abfragezahl); Formular „Neu“ im Verein mit Auswahl des Veranstalters, wo es heute einen gibt.

- [ ] Tests: `test_club_lists_include_departments`, `test_club_filter_by_department`,
  `test_club_list_query_count`, `test_new_in_club_defaults_to_club`.
- [ ] FAIL, umsetzen, grün. Commit `feat: Vereinsbereich mit allen Abteilungen`.

**Abschluss Teil A:** Gesamtprüfung (Opus), Fix-Welle, Hilfe (Kapitel neu gegliedert nach Bereichen für die
Verwaltung), Screenshots, E2E, Prüfkette, Draft-PR.

## Teil B – Familie und Zu tun

### Task 5: „Ich“ mit Familie

**Files:** `portal/events/views.py`/Templates (Termine: Zeilen mit Person, Leiste „Alle · <Name> …“ nur bei
Vertretung, ohne eigene Person ohne Mitgliedschaft; „Alle“, „Favoriten“, Veranstalter-Filter bleiben), Meldungen und
Knöpfe mit Namen, `portal/people` „Daten“ mit Reitern je Person, Tagesplan/Abrechnung/Nachweise unverändert in den
Bedingungen.

- [ ] Tests: `test_family_bar_only_with_representation`, `test_family_bar_without_self`, `test_rows_name_person`,
  `test_messages_name_person`, `test_data_tabs_per_person`.
- [ ] FAIL, umsetzen, grün. Commit `feat: Ich mit Familie`.

### Task 6: Startseite mit „Zu tun“ und Übersichten

**Files:** Create `portal/core/todo.py` (`Todo(text, label, url, area_scope)`, `register(func)`, `collect(user)`),
Registrierungen in billing (Stunden bestätigen, Einreichen mit Frist, Freigaben), compliance (Erklärung/Nachweis
fehlt/läuft ab, Einwilligung zu entscheiden, Nachweise prüfen), privacy (Löschungen mit Sperre/nicht zugestellt),
Startseite `core/home.html`, Übersichten der Abteilung und des Vereins (`<scope>/`), Tests.

- [ ] Tests: `test_todo_collects_all_areas`, `test_todo_links_into_right_area`, `test_todo_empty_state`,
  `test_todo_query_count`, `test_area_overview_rights`.
- [ ] FAIL, umsetzen, grün. Commit `feat: Zu tun und Übersichten`.

### Task 7: Hilfe, Doku, E2E

**Files:** Hilfe neu gegliedert (Erste Schritte, Ich und meine Familie, Für Übungsleiter, Für Abteilungen, Für den
Verein, Datenschutz), Screenshots, `docs/adr/0020-bereiche.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md` (Regel
„Oberfläche“: Bereiche), `e2e/bereiche.spec.ts` (Elternteil ohne Amt, Abteilungsleiter, Vereinsleiter mit Umschalter
und Weiterleitung).

- [ ] Docs über `docs-writer`, E2E und Screenshots über `e2e-runner`, Prüfkette. Commit `docs: Hilfe und ADR zu den Bereichen`.

**Abschluss Teil B:** Gesamtprüfung (Opus), Fix-Welle, Draft-PR.
