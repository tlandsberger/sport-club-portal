# Architektur – Vereinsportal

Der fachliche Entwurf steht in [`docs/superpowers/specs/`](superpowers/specs/); dieses Dokument beschreibt den
technischen Aufbau und wächst mit den Etappen.

## Ziele

| Leitlinie | Umsetzung |
|---|---|
| **Vereinsneutral** | Kein Vereins- oder Sportart-Bezug im Code; Vereinsinhalte (Name, Logo, Farben) stehen im Portal (`Club`), `scripts/check_neutral.py` prüft das in der CI |
| **Erweiterbarkeit** | Eine Django-App pro Fachbereich; Fachbereiche hängen nur über Services und Modelle von `people` und `club` ab |
| **Wartungsarm** | Wenige Abhängigkeiten, ein Container, SQLite statt Datenbankserver, automatische Updates, Tests und Releases |
| **Benutzerfreundlich** | Handy zuerst, als App installierbar, hell/dunkel, barrierefrei (WCAG AA), Texte per Du |

## Überblick

```
Browser / installierte App (PWA)
        │ HTTPS
        ▼
Reverse-Proxy (TLS) ─▶ sport-club-portal (Docker)
                        ├─ Gunicorn + Django (Seiten, statische Dateien)
                        ├─ Zeitplaner (Backup 02:00, Aufräumen, alle 5 Min. kurze Jobs)
                        └─ /data: portal.sqlite3, backups/
                        ──▶ SMTP laut Vereinseinstellung (Einladungen, Anmeldecodes, Sicherheitshinweise)
```

## Module

| App | Inhalt | Stand |
|---|---|---|
| `portal.core` | App-Rahmen, Startseite und Menü (`navigation.py`), Bausteine, PWA (Manifest, Service Worker), Healthcheck, Backup, Zeitplaner, Änderungsprotokoll (`AuditEntry`, bezogen auf `person_id`/`user_id`), technische Verwaltung (`PortalAdmin`) | vorhanden |
| `portal.club` | Verein (`Club`, genau ein Datensatz), Abteilungen, Piktogramme, Mail-Versand (`MailSettings` mit verschlüsseltem Passwort, Backend `mail.PortalEmailBackend`, [ADR 0007](adr/0007-einrichtung-und-mail-versand-im-portal.md)), Branding zur Laufzeit (`branding.py`), Bildprüfung (`images.py`), Einstellungsseiten unter „Verein“ | vorhanden |
| `portal.people` | Personen, Vereins- und Abteilungsmitgliedschaft, Rollen, Vertreter, eigene Felder je Abteilung, Rechte (`rights.py`), Services, CSV-Import, Personenverwaltung, „Meine Daten“, Demodaten (`seed_demo`) | vorhanden |
| `portal.accounts` | Benutzer (1:1 zur Person), Einladungen, Anmeldung mit allauth (Passkey, Passwort, Mail-Code), „Meine Anmeldung“, E-Mail-Adresse ändern, Einrichtung des Portals beim ersten Start (`setup.py`, `SetupCode`, Befehl `setup_code`, [ADR 0007](adr/0007-einrichtung-und-mail-versand-im-portal.md)) | vorhanden |
| `portal.notifications` | Push-Benachrichtigungen mit Mail als Ersatz, Empfänger über `people.services.recipients` | vorhanden |
| `portal.help` | Hilfe im Portal: Kapitel je Rolle, Kontext-Links | vorhanden |

Die Modelle von `club` kennen keine Personen; `people` baut auf ihnen auf, `accounts` hängt an `people`, `notifications` nutzt
alle drei. Die Seiten unter „Verein“ prüfen ihre Rechte über `people.rights`.

`people` und `accounts` hängen gegenseitig voneinander ab: `accounts.User` verweist auf die Person, und `people` nutzt
die Services von `accounts` für Einladungen und Zugänge (Personenseite, Löschen in der technischen Verwaltung,
Demodaten). Modelle und Services von `people` importieren `accounts` nur in Funktionen oder für Typen, damit die
Modelle sich nicht im Kreis laden.

Die Modelle und der Zeitplaner von `core` kennen die Fachbereiche nicht; Fach-Apps melden ihre Jobs selbst an
(`core.scheduler.register_daily`, `register_periodic`), Aktionen in Benachrichtigungen ebenso
(`notifications.services.register_action`). Die Seiten von `core` nutzen aber `club` (Name, App-Icon
und Branding für Startseite, Manifest, Service Worker) und `people.rights` (Menü „Technik“ und Bausteine nur für
Vereinsadministratoren). Künftige Fachbereiche hängen nur über Services und Modelle von `people` und `club` ab.

## Personen und Rollen

Die **Person** ist die Basis für alle, die das Portal kennt: Name, Geburtsdatum, Geschlecht, Anschrift, E-Mail, Telefon.
Nur der Name ist Pflicht. Der **Benutzer** (`accounts.User`, `AUTH_USER_MODEL`) ist keine eigene Person, sondern die
Anmeldung einer Person (1:1).

| Bestandteil | Speicherung |
|---|---|
| Vereinsmitgliedschaft | `ClubMembership`, eine Zeile je Person (Eintritt, Austritt, Mitgliedsnummer); ein Wiedereintritt überschreibt die Zeile |
| Abteilungsmitgliedschaft | `DepartmentMembership`, eine Zeile je Abteilung und Zeitraum; Wiedereintritt legt eine neue an, Überschneidungen sind verboten |
| Rollen mit Bezug | `RoleAssignment` (Übungsleiter, Abteilungsleiter, Abteilungsadministrator, Vereinsleiter, Vereinsadministrator) mit Abteilung oder ohne (Verein) |
| Vertreter | `Representation` (m:n zwischen Personen) |
| Eigene Felder | `FieldDefinition` und `FieldOption` je Abteilung; die Werte stehen als JSON im `DepartmentProfile` je Person und Abteilung |

Rollen sind feste Typen im Code, keine Daten. Der Benutzer, der Vertreter und das Vereinsmitglied sind keine Zeilen in
`RoleAssignment`, sondern ergeben sich aus den Tabellen darüber. Austritt aus dem Verein beendet offene
Abteilungszeiträume am selben Tag. Am Austrittstag ist die Person noch Mitglied. Die Abteilungsrollen enden sofort, wenn der
Austritt schon zurückliegt; sonst entzieht sie der tägliche Job `people.services.remove_roles_after_leaving` am Tag nach
dem Austritt (nur Rollen, die es am Austrittstag schon gab). Begründung: [ADR 0002](adr/0002-personen-und-rollen.md),
[ADR 0003](adr/0003-abteilungen-zeitraeume-und-felder.md).

Hat der Verein genau eine aktive Abteilung (Einspartenverein), blendet die Oberfläche Abteilungsauswahl, -spalten und
-filter aus und legt neue Abteilungsmitgliedschaften in dieser Abteilung an. Einen Schalter dafür gibt es nicht.

## Rechte

Alle Prüfungen stehen in `portal/people/rights.py` und fragen immer mit Bezug (Verein oder Abteilung X). Views prüfen mit
`rights_required` bzw. den Funktionen dort; Templates spiegeln das nur. Objekte außerhalb der Sicht (`visible_persons`)
antworten mit 404, sichtbare Objekte ohne Änderungsrecht mit 403.

- Vereinsrollen umfassen die Abteilungsrollen.
- Rumpfdaten, Mitgliedschaften, Abteilungen und CSV-Import: nur der Verein.
- Einladen, Rollen der eigenen Abteilung, Vertreter und Werte eigener Felder: auch die Abteilung, bei Personen, die
  ganz zu ihren Abteilungen gehören.
- Administratoren erteilen keine Freigaben (`can_approve` prüft die Leiterrolle).

Die Einzelheiten und Ausnahmen: [ADR 0004](adr/0004-rechte-mit-abteilungsbezug.md),
[ADR 0006](adr/0006-eigene-freigabe-an-der-rolle.md).

## Branding zur Laufzeit

Name, Logos, App-Icon, Farben und Piktogramme des Vereins und der Abteilungen stehen im Portal (`Club`, `Department`).
Die Farben liefert das Portal als CSS-Datei je Geltungsbereich (`/branding/verein.css`,
`/branding/abteilung/<id>.css`) mit `?v=<branding_version>`; so bleibt die CSP ohne Inline-Styles. Bilder werden beim
Hochladen geprüft und als PNG neu kodiert, Favicon und App-Icons entstehen daraus auf dem Server. Begründung:
[ADR 0005](adr/0005-branding-zur-laufzeit.md).

## Erscheinungsbild

Tailwind CSS mit DaisyUI-Komponenten im Standard, nur die Farben als eigene Themes `portal-light`/`portal-dark`
(`portal/assets/app.css`) mit neutralen Standardfarben. Seitennavigation am Desktop fest, am Handy ausklappbar.
Systemschrift. Hell als Standard, dunkel nach Geräteeinstellung oder Umschalter.

## Sicherheit und Datenschutz

- Content Security Policy ohne Inline-Skripte, keine externen Quellen (keine CDNs, keine fremden Schriften).
- HSTS, `X-Frame-Options: DENY`, sichere Cookies, CSRF-Schutz.
- Anmeldung mit Passkey, Passwort oder Mail-Code (allauth); keine Selbstregistrierung, Zugänge nur per Einladung.
  Einladungslinks öffnen nur eine Einrichtungs-Sitzung, damit Mail-Scanner keinen Zugang bekommen. Den ersten
  Vereinsadministrator legt die Einrichtungsseite an, solange es keinen Benutzer gibt; sie verlangt einen Code aus dem
  Container-Log und nutzt dieselbe Einrichtungs-Sitzung für Passkey bzw. Passwort.
- Rechte nur auf dem Server (`portal/people/rights.py`).
- Hochgeladene Bilder werden geprüft und neu kodiert; SVG wird nicht angenommen. Dateien liefert das Portal nur über
  Views aus, es gibt keine öffentliche Medien-URL.
- Änderungsprotokoll (1 Jahr) mit Bezug auf Person und Benutzer; Einträge lassen sich über `audit.forget_person` bzw.
  `audit.forget_user` löschen.
- Technische Verwaltung (Django-Admin) nur für Vereinsadministratoren; Änderungen daran werden protokolliert.

## Qualität und Wartung

- **CI** bei jedem Push: Conventional Commits, ruff, Vereinsneutralität, mypy, Migrationen, pytest, Image-Bau,
  Smoke-Test, E2E (Playwright) mit axe-Barrierefreiheitsprüfung.
- **Renovate** aktualisiert Python-, npm-, Docker- und Action-Versionen.
- **Release** jeden Sonntag 23 Uhr, wenn es neue Commits gibt: Version aus den Commits, Tag, GitHub-Release mit
  Changelog, Image `ghcr.io/tlandsberger/sport-club-portal`.

## Fahrplan

Jede Etappe ist ein eigener Pull Request mit Tests, E2E, Hilfe, ADRs und Doku. Das Portal ist erst nach Etappe 5 bereit
für den produktiven Einsatz.

| Etappe | Inhalt | Stand |
|---|---|---|
| 1 | **Fundament:** Projektgerüst, CI/CD, Anmeldung und Einladungen, Personen und Rollen, Abteilungen mit Zeiträumen und Feldern, Vertreter, Rechte-Modul, Branding und Texte, Personenverwaltung mit CSV-Import, „Meine Daten“, Änderungsprotokoll, Push-Mechanik, Hilfe-Gerüst | ✅ |
| 2 | Veranstaltungen und Termine, Gäste, Schnellzugang, Kalender, Folgen, Anhänge, Export, Ferien und Feiertage | offen |
| 3 | Übungsleiterabrechnung mit neuem PDF | offen |
| 4 | Erklärungen und Nachweise | offen |
| 5 | Datenschutz vollständig (Auskunft, Löschjobs, Volljährigkeit, Gäste nach 90 Tagen), Abschluss von Hilfe und Betriebsdoku | offen |

Danach, als eigener Schritt mit Freigabe des Maintainers: Produktions-Stack und Inbetriebnahme beim Verein.
