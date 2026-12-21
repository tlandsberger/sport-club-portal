# 0001 – Technische Grundlagen

- Status: angenommen; erster Zugang und Mail-Versand teilweise ersetzt durch [0007](0007-einrichtung-und-mail-versand-im-portal.md)
- Datum: 2026-12-21

## Kontext

Das Vereinsportal bedient Ein- und Mehrspartenvereine. Alle Mitglieder, Übungsleiter und die Vereinsleitung arbeiten
damit am Handy und am Rechner, und jeder Verein soll es selbst betreiben können. Dieser ADR legt die technische Basis
fest, auf die spätere ADRs verweisen. Das Datenmodell (Personen mit Rollen, Abteilungen, Rechte, Branding) folgt in den
ADRs [0002](0002-personen-und-rollen.md) bis [0005](0005-branding-zur-laufzeit.md).

Die ADR-Reihe beginnt bei 0001, die Datenbank startet leer, die Migrationen bei `0001_initial` je App.

## Entscheidung

| Thema | Entscheidung |
|---|---|
| Technik | Django mit serverseitigem Rendering, htmx für Teil-Aktualisierungen, eine App pro Fachbereich, Fachlogik in Services, PWA (Manifest, schlanker Service Worker), mypy und ruff |
| Anmeldung | django-allauth: Passkey, Passwort (Argon2, mind. 10 Zeichen) und Mail-Code gleichwertig, kein erzwungener zweiter Faktor, keine Selbstregistrierung, Zugänge nur per Einladung (7 Tage), Einrichtungs-Sitzung gegen Mail-Scanner, Sitzungen in der Datenbank; erster Vereinsadministrator über die Einrichtungsseite mit Code aus dem Log ([0007](0007-einrichtung-und-mail-versand-im-portal.md)) |
| Passkeys | Name nach dem Anlegen automatisch vorschlagen, Zuordnung lokal ohne Abruf |
| Datenbank | SQLite im Volume, WAL, `IMMEDIATE`-Transaktionen, ein Gunicorn-Worker mit Zeitplaner-Thread, nächtliches Backup mit der Backup-API |
| Backup vor Migrationen | Der Entrypoint sichert vor offenen Migrationen, das Backup fällt nach dem nächsten regulären Backup weg |
| Wartung und Releases | Conventional Commits, CI mit ruff, mypy, Migrationen, pytest, Image, Smoke-Test, E2E mit axe und Screenshot-Vergleich, Renovate, wöchentliches Release aus den Commits (git-cliff), Image `ghcr.io/tlandsberger/sport-club-portal` |
| Betrieb | ein Container mit Volume `/data`, Konfiguration nur über `PORTAL_*` (siehe `docs/betrieb.md`); der Mail-Versand ist keine Umgebungsvariable, sondern Vereinseinstellung ([0007](0007-einrichtung-und-mail-versand-im-portal.md)) |
| Testinstanz | Image `:main` nach grüner CI auf `main` |
| Versionierung | Migrationen je App ab `0001_initial`; ab 1.0 abwärtskompatibel, nur ergänzen |
| Oberfläche | Tailwind CSS 4 mit DaisyUI 5, Komponenten wie dokumentiert, nur Farben angepasst, Seitennavigation als Drawer; Themes `portal-light`/`portal-dark` mit neutralen Standardfarben, die der Verein zur Laufzeit anpasst ([0005](0005-branding-zur-laufzeit.md)) |
| Theme-Umschalter und Fußzeile | DaisyUI-Theme-Controller, Wahl im Browser gemerkt, Fußzeile mit Version |
| Einheitliche Bedienung | Seiten erweitern `layouts/page.html`: Seitenkopf, eine Hauptaktion (am Handy in der Aktionsleiste), alles Weitere im Menü „Weitere Aktionen“, Löschen nur dort |
| Hilfe | Kapitel als Django-Templates in `portal.help`, Sichtbarkeit nach Rechten, Kontext-Link `help_link`, Screenshots aus Playwright |
| Feste Rollen im Code | Rollen sind feste Typen, keine Django-Gruppen oder Einzelberechtigungen; Rechte als getestete Funktionen an einer Stelle (`people/rights.py`, [0004](0004-rechte-mit-abteilungsbezug.md)) |
| Benachrichtigungen | Tägliches als Push-Benachrichtigung, sonst Mail; Einladung, Anmeldecode, Sicherheit des Zugangs und neue Verknüpfungen immer per Mail; Empfänger sind die Benutzer der Person, sonst ihrer Vertreter |
| E-Mail-Adresse ändern | erst bestätigen, dann gilt sie; Hinweis an die alte Adresse |
| Datenschutz | Änderungsprotokoll mit `AuditEntry` (Bezüge als IDs `person_id`/`user_id`, Protokoll in Services und Views, nicht über Signale), 1 Jahr Aufbewahrung |
| Technische Verwaltung | jedes Modell im Admin, abgeleitet von `PortalAdmin`, Änderungen protokolliert, Geheimnisse als `secret_fields`, nur für Vereinsadministratoren |
| CSV-Import | Spaltenzuordnung, Vorschau, Dubletten zusammenführen, löscht nie; für Personen mit Mitgliedschaften und Abteilungsfeldern, nur durch den Verein |

## Konsequenzen

- ➕ Spätere ADRs verweisen auf eine gemeinsame Basis und müssen sie nicht wiederholen.
- ➕ Wenige, bewährte Bausteine; der Aufwand steckt im Kern (Personen, Rechte, Branding).
- ➕ Ein Container mit einem Volume ist für jeden Verein einfach zu betreiben und zu sichern.
- ➖ SQLite mit einem Worker begrenzt die Skalierung; für die Größe eines Vereins reicht das.

## Verworfene Alternativen

- **Single-Page-App mit getrenntem Backend:** mehr Technik und Aufwand im Betrieb, ohne Gewinn für die Aufgaben eines
  Vereins.
- **Django-Gruppen und Einzelberechtigungen für Rechte:** Der Bezug zu Verein oder Abteilung ließe sich damit nicht
  abbilden und wäre schwer zu testen.
- **Frei konfigurierbare Rollen:** Rechte würden zu Konfiguration, die niemand vollständig prüfen kann.
