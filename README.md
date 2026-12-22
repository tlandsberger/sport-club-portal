# Vereinsportal

Vereinsneutrales Portal für Ein- und Mehrspartenvereine: Personen, Rollen, Abteilungen und Vereinsbranding an einem
Ort. Läuft im Browser und lässt sich auf dem Handy als App installieren.

## Stand

Etappe 1 (Fundament) ist fertig: Anmeldung mit Einladung, Personen mit Rollen, Abteilungen mit Zeiträumen und eigenen
Feldern, Vertreter, Rechte, Branding für Verein und Abteilungen, Personenverwaltung mit CSV-Import, „Meine Daten“,
Push-Benachrichtigungen und Hilfe. Dazu aus Etappe 2 Veranstaltungen und Termine mit Zielgruppen, An- und Abmeldung,
Übungsleitern, Stunden, Ferien und Feiertagen. Gäste, Kalender-Abo, Anhänge und Export sowie Abrechnung, Nachweise und
der vollständige Datenschutz folgen. Bis dahin ist das Portal noch nicht bereit für den Einsatz in einem Verein. Den Fahrplan beschreibt
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), den fachlichen Entwurf [`docs/superpowers/specs/`](docs/superpowers/specs/),
die Entscheidungen [`docs/adr/`](docs/adr/).

## Technik auf einen Blick

| Bereich | Technik |
|---|---|
| Anwendung | Django 6 (Python 3.15), eine App pro Fachbereich |
| Oberfläche | Tailwind CSS mit DaisyUI, Seitennavigation, htmx, PWA |
| Daten | SQLite im Volume, nächtliche Backups |
| Betrieb | ein Docker-Container |
| Wartung | Renovate, CI mit Unit-, E2E-, Barrierefreiheits- und Screenshot-Tests, wöchentliches Release |

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), Betrieb: [`docs/betrieb.md`](docs/betrieb.md),
Entscheidungen: [`docs/adr/`](docs/adr/).

## Entwickeln

Voraussetzungen: [uv](https://docs.astral.sh/uv/) und Node.js 24.

```bash
uv sync                      # Python-Abhängigkeiten
npm ci && npm run vendor     # Icons und htmx kopieren, CSS bauen (portal/static/vendor)
export PORTAL_DEBUG=true
uv run python manage.py migrate
uv run python manage.py seed_demo         # optional: Demodaten des fiktiven „TSV Musterstadt“
uv run python manage.py runserver         # http://localhost:8000
```

Den ersten Vereinsadministrator richtest du im Browser ein: Beim Start gibt `manage.py setup_code` einen
Einrichtungscode aus (im Container steht er im Log); damit öffnet die Seite „Portal einrichten“. Den Mail-Versand
stellt der Vereinsadministrator danach unter „Verein“ → „E-Mail-Versand“ ein. Mails gehen lokal auf die Konsole,
solange er fehlt.

Prüfen wie die CI:

```bash
uv run ruff format --check . && uv run ruff check . && uv run python scripts/check_neutral.py \
  && uv run mypy portal && uv run pytest
```

E2E-Tests gegen das Docker-Image: [`e2e/README.md`](e2e/README.md).

## Mitarbeiten

Das Portal nennt weder einen Verein noch eine Sportart; `scripts/check_neutral.py` prüft das in der CI. Vereinsinhalte
(Name, Logo, Farben, Texte) stehen im Portal, nie im Code. Oberfläche und Doku sind Deutsch in Du-Form, Code-Bezeichner
englisch. Die Regeln für die Arbeit am Code stehen in [`CLAUDE.md`](CLAUDE.md).

Commits folgen den [Conventional Commits](https://www.conventionalcommits.org/de/) (`feat:`, `fix:`, `docs:` …),
die CI prüft das. Daraus entstehen jeden Sonntag automatisch Version, Changelog und Image.
