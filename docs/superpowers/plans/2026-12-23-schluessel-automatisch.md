# Schlüssel automatisch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Geheimschlüssel und VAPID-Schlüssel ohne Variablen; Geheimschlüssel über die Oberfläche exportieren und
importieren.

**Architecture:** `portal/core/secret_key.py` (ohne Django-Importe, von `settings.py` genutzt), VAPID-Paar als
Einzelzeile in `portal.notifications` mit Zugriff nur über `notifications.services`; Seite in `portal.club` neben
„E-Mail-Versand“.

**Tech Stack:** Django 6.1, allauth (`reauthentication_required`), cryptography (vorhanden), pytest, Playwright+axe.

**Spec:** `docs/superpowers/specs/2026-12-23-schluessel-automatisch-design.md` (bindend).

## Global Constraints

- Alles aus `CLAUDE.md` (Rechte über `people.rights`, Audit, `PortalAdmin` mit `secret_fields`, CSP, DaisyUI, Hilfe im
  selben PR, axe, test-first, Vereinsneutralität, Du-Form).
- Variablen haben immer Vorrang; ohne Variable: Datei bzw. Datenbank. Kein Schlüssel erscheint je in Log, Protokoll,
  Seite oder Fehlermeldung.
- Datei `secret_key`: atomar (`O_CREAT|O_EXCL` bzw. temporäre Datei + `os.replace`), Rechte 600, beim Import `.bak`.
- Nur Vereinsadministratoren, nur nach erneuter Anmeldung.

## Review Focus

1. **Zwei Prozesse starten gleichzeitig ohne Datei:** genau ein Schlüssel, beide lesen denselben – Task 1
   (`test_concurrent_create_yields_one_key`).
2. **Import eines ungültigen Werts (Leerzeichen, zu kurz, Datei mit Zeilenumbruch am Ende):** Zeilenumbruch am Ende
   wird entfernt, sonst Fehlermeldung, Datei unverändert – Task 2 (`test_import_validation`).
3. **Vereinsleiter ruft die Seite auf:** 403 – Task 2 (`test_keys_page_rights`).
4. **Variable gesetzt:** Seite zeigt „aus der Variable“, Export/Import 403 – Task 2 (`test_env_key_locks_page`).

---

### Task 1: Schlüssel automatisch erzeugen

**Files:** Create `portal/core/secret_key.py`, `portal/core/tests/test_secret_key.py`; Modify `portal/settings.py`,
`portal/notifications/models.py` (+ `VapidKeys`), `services.py` (`vapid_keys() -> tuple[str, str]`,
`push_notifications_enabled`, Versand), `templatetags/notifications.py`, `admin.py` (`secret_fields`), Migration,
Tests in `portal/notifications/tests/`.

**Interfaces:**
- `secret_key.load_or_create(path: Path) -> str`, `secret_key.validate(value: str) -> str` (getrimmt; `ValueError` mit
  deutschem Text), `secret_key.replace(path: Path, value: str) -> None` (mit `.bak`).
- `notifications.services.vapid_keys() -> tuple[str, str]` (Variable, sonst Datenbank, sonst erzeugen und speichern).

- [ ] Tests: `test_creates_file_with_mode_600`, `test_reads_existing_file`, `test_concurrent_create_yields_one_key`,
  `test_env_wins` (Einstellungen), `test_vapid_generated_once`, `test_vapid_env_wins`,
  `test_push_enabled_without_env`.
- [ ] FAIL, umsetzen, grün; `generate_vapid_keys` bleibt (Hilfetext anpassen).
- [ ] Commit `feat: Schlüssel beim ersten Start automatisch erzeugen`.

### Task 2: Seite „Schlüssel“, Hilfe, Betrieb, ADR

**Files:** `portal/club/views.py`, `urls.py`, `forms.py`, Template `club/keys.html`, Menü/Unternavigation von „Verein“,
Tests `portal/club/tests/test_keys.py`, `e2e/pages.spec.ts`, Hilfe `verein.html` (+ Screenshot in `e2e/hilfe.spec.ts`),
`docs/betrieb.md`, `docs/adr/0019-schluessel-automatisch.md`, ADR-README, `CLAUDE.md` (Konfiguration).

- [ ] Tests: `test_keys_page_rights`, `test_keys_page_requires_reauthentication`, `test_export_download`,
  `test_import_validation`, `test_import_writes_file_and_backup`, `test_env_key_locks_page`, `test_audit_without_key`.
- [ ] FAIL, umsetzen, grün; E2E und Hilfe-Screenshots über `e2e-runner`.
- [ ] Commit `feat: Geheimschlüssel exportieren und importieren`.

### Abschluss

Gesamtprüfung (Opus), Prüfkette, Draft-PR „Schlüssel automatisch“.
