# Etappe 1 – Fundament: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Lauffähiges, vereinsneutrales Portal mit Anmeldung, Personen und Rollen, Abteilungen mit Zeiträumen und
eigenen Feldern, Vertretern, zentralem Rechte-Modul, Branding, Personenverwaltung mit CSV-Import, „Meine Daten“,
Push-Mechanik, Hilfe-Gerüst, CI/CD.

**Architecture:** Neues Repo `tlandsberger/sport-club-portal`. Was nichts von Personen und Rollen weiß (Rahmen, Backup,
Zeitplaner, Push-Mechanik, Hilfe-Gerüst), bildet das Grundgerüst. Der Kern besteht aus den Apps `portal.club` (Verein,
Abteilungen, Branding), `portal.people` (Personen, Rollen, Felder, Rechte) und ein umgebautes `portal.accounts` (Rolle
Benutzer, 1:1 zur Person). Fachbereiche hängen nur über Services und Modelle von `people` und `club` ab.

**Tech Stack:** Python 3.15, Django 6.1, django-allauth[mfa], django-htmx, fpdf2, pywebpush, Pillow (neu), SQLite,
Tailwind CSS 4 + DaisyUI 5, htmx, Playwright + axe, uv, npm, Docker, GitHub Actions, Renovate.

**Spec:** `docs/superpowers/specs/2026-12-20-vereinsportal-design.md`. Lies die Abschnitte 5, 6, 7 und 11 vor jeder
Aufgabe; dieser Plan setzt sie voraus.

## Global Constraints

- Kein Vereins- oder Sportart-Bezug im Code, in Templates, Tests oder Hilfetexten. Beispiel- und Testdaten nutzen den fiktiven „TSV Musterstadt“ mit den Abteilungen
  „Leichtathletik“ und „Turnen“. Die Prüfung `scripts/check_neutral.py` (Task 1) läuft in der CI.
- Oberfläche, Doku, Kommentare auf Deutsch in Du-Form; Code-Bezeichner englisch.
- Conventional Commits; jeder Commit endet mit den Attributionszeilen der Sitzung.
- Keine Inline-Skripte oder -Styles (CSP), keine externen CDNs oder Schriften. JavaScript nur als Datei unter
  `portal/static/js/`.
- Farben in Templates nur über DaisyUI-Farbrollen. Hinweise und Badges nie Gelb oder Gold. Warnungen und Fehler als
  `alert alert-soft alert-error`.
- Seiten erweitern `layouts/page.html` (eine Hauptaktion, weitere Aktionen im Menü „Weitere Aktionen“).
- Rechte nur auf dem Server über `portal/people/rights.py`. Kein Zugriff → 404 bei Objekten außerhalb der Sicht,
  403 bei sichtbaren Objekten ohne Änderungsrecht.
- Jede Änderung an personenbezogenen Daten protokolliert `portal.core.audit.log` (mit `snapshot`/`diff`).
- Jedes Modell in der `admin.py` seiner App, abgeleitet von `portal.core.admin.PortalAdmin`; Tokens als `secret_fields`.
- Betriebskonfiguration nur über `PORTAL_*`; Vereinsinhalte nur im Portal (Modell `Club`).
- Begriffe: „Benutzer“, „Person“, „Vereinsmitglied“, „Abteilungsmitglied“, „Übungsleiter“, „Abteilungsleiter“,
  „Abteilungsadministrator“, „Vereinsleiter“, „Vereinsadministrator“, „Vertreter“, „Gast“, „Push-Benachrichtigung“,
  „Passkey“.
- Prüfen vor jedem Commit: `uv run ruff format . && uv run ruff check --fix . && PORTAL_SECRET_KEY=ci uv run mypy portal && uv run pytest`.
- Migrationen starten bei `0001_initial` je App.

## Review Focus

1. **Einspartenverein** (genau eine aktive Abteilung): Abteilungsauswahl, -spalten und -filter verschwinden, neue
   Abteilungsmitgliedschaften landen ohne Auswahl in dieser Abteilung (Test in Task 2 und Task 7).
2. **Wiedereintritt mit Überschneidung oder vor dem Vereinseintritt**: verständliche Fehlermeldung im Formular, kein
   500 (Tests in Task 3 und Task 7).
3. **Feld geändert oder Auswahlwert gelöscht, nachdem Werte existieren**: Anzeige „(gelöschter Wert)“, Speichern
   anderer Felder klappt weiter (Test in Task 6).
4. **Abteilungsbranding vom Verein abgeschaltet**: Abteilungs-CSS liefert nur einen Kommentar, Logo fällt auf den
   Verein zurück, gespeicherte Werte bleiben (Test in Task 9).
5. **CSV mit BOM, cp1252-Umlauten, Semikolon und doppelten Zeilen**: korrekt gelesen, Dubletten zusammengeführt statt
   doppelt angelegt (Test in Task 8).

---

## Dateistruktur

```
sport-club-portal/
├─ .claude/                      # Agenten-Texte vereinsneutral
├─ .github/workflows/            # ci.yml, release.yml, main-image.yml (live-check.yml entfällt)
├─ CLAUDE.md, README.md          # neu, vereinsneutral
├─ Dockerfile, docker-entrypoint.sh, gunicorn.conf.py, renovate.json, cliff.toml, manage.py, conftest.py
├─ pyproject.toml, package.json  # Name sport-club-portal
├─ scripts/                      # vendor.mjs, check_commits.py, check_neutral.py (neu); make_icons.py entfällt
├─ docs/ARCHITECTURE.md, docs/betrieb.md, docs/adr/0001…0006
├─ e2e/                          # Gerüst und Specs
└─ portal/
   ├─ settings.py, test_settings.py, urls.py, wsgi.py
   ├─ assets/app.css             # Themes portal-light/portal-dark (neutrale Standardfarben)
   ├─ core/                      # Grundgerüst: audit, admin, backup, middleware, ordering, scheduler, usage, navigation, PWA
   ├─ club/                      # neu: Club, Department, Pictogram, branding.py, images.py, Einstellungsseiten
   ├─ people/                    # neu: Person, Rollen, Felder, rights.py, services.py, fields.py, csv_import.py, Seiten
   ├─ accounts/                  # umgebaut: User↔Person, Einladungen, allauth, „Meine Anmeldung“
   ├─ notifications/             # Push-Mechanik, Empfänger über people.services.recipients
   ├─ help/                      # Gerüst, Kapitel
   ├─ locale/de/LC_MESSAGES/     # allauth-Texte, Begriffe angepasst
   ├─ templates/                 # vereinsneutral
   └─ static/js/                 # Skripte des Grundgerüsts
```

---

### Task 1: Projektgerüst, Core und CI

**Files:**
- Create (Grundgerüst anlegen): alles oben außer `portal/accounts`, `portal/club`, `portal/people`. Nicht anlegen:
  Fachbereiche der späteren Etappen, Vereinslogos, `scripts/make_icons.py` (Icons erzeugt das Portal selbst), einen
  Live-Check-Workflow. Von `e2e/` nur `helpers.ts`, `global-setup.ts` und `README.md`.
- Create: `scripts/check_neutral.py`, `portal/core/tests/test_neutral.py`
- Modify: `portal/settings.py`, `portal/urls.py`, `portal/core/context_processors.py`, `portal/templates/**`,
  `portal/assets/app.css`, `pyproject.toml`, `package.json`, `.github/workflows/*.yml`

**Interfaces:**
- Produces: `portal.core.audit.log(area, action, description, *, actor, person_id=None, changes=None)`,
  `audit.snapshot`, `audit.diff`, `audit.forget_person(person_id) -> int`, `audit.forget_user(user_id) -> None`;
  `portal.core.models.Area` mit den Werten `people`, `accounts`, `club`, `notifications`;
  `portal.core.scheduler.register_daily/register_periodic`; `portal.core.admin.PortalAdmin`.
- `AuditEntry` bezieht sich über `person_id` (Integer, kein Fremdschlüssel).

- [ ] **Step 1: Repo-Grundlage kopieren.** Dateien wie oben übernehmen; in `pyproject.toml` `name = "sport-club-portal"`,
  Beschreibung „Vereinsportal für Ein- und Mehrspartenvereine“, `Pillow` als Laufzeit-Abhängigkeit ergänzen, dann
  `uv lock`. In `package.json` den Namen auf `sport-club-portal-assets`. Image-Name in Workflows und `Dockerfile`-Labels
  `ghcr.io/tlandsberger/sport-club-portal`.
- [ ] **Step 2: Neutralitätsprüfung als Test schreiben.**

```python
# portal/core/tests/test_neutral.py
from scripts.check_neutral import find_violations


def test_no_club_specific_terms():
    assert find_violations() == []
```

  `find_violations() -> list[str]` durchsucht `portal/`, `e2e/`, `docs/`, `scripts/` (ohne sich selbst), `.claude/`, `.github/`, `README.md` und `CLAUDE.md`,
  case-insensitive, nach Vereins-, Orts- und Sportartbezügen (Muster im Skript); liefert `"pfad:zeile: wort"`.
  Wortgrenzen beachten, wo ein Wort in anderen Wörtern vorkommt.
- [ ] **Step 3: Test ausführen.** `uv run pytest portal/core/tests/test_neutral.py` → FAIL mit den Fundstellen.
- [ ] **Step 4: Neutralisieren.**
  - `context_processors.portal` liefert nur Version, Versions-URL; Vereinsdaten kommen in Task 9 aus `Club`.
  - `app.css`: Themes `portal-light`/`portal-dark` mit neutralen Standardfarben (primary `#1d4ed8`, dunkel `#60a5fa`),
    `theme-init.js` und Theme-Controller auf die neuen Namen.
  - `admin.site.site_header = "Technische Verwaltung"`.
  - Templates: alle Vereinsnamen durch `{{ club.name }}` bzw. `{{ club.short_name }}` ersetzen (Variable kommt in Task 2).
  - Navigation (`core/navigation.py`): nur Startseite, Hilfe und die Einträge aus Task 7 und 9.
  - `RELEASES_URL` auf das neue Repo.
  - `portal/urls.py`: nur core, accounts, people, club, notifications, help.
  - `scripts/check_neutral.py` als CI-Schritt „Vereinsneutral“ in `ci.yml` nach „Lint“.
- [ ] **Step 5: Tests ausführen.** `uv run pytest portal/core` → PASS. Übernommen werden nur Core-Tests ohne Import
  anderer Apps (`test_client_ip`, `test_navigation`, `test_form_layout`, `test_page_layout`, Backup- und
  Scheduler-Teile aus `test_core`); `test_admin` und `test_mail_templates` folgen angepasst in Task 4.
- [ ] **Step 6: Commit.** `chore: Projektgerüst, Core und CI vereinsneutral anlegen`

### Task 2: Verein und Abteilungen

**Files:**
- Create: `portal/club/{__init__,apps,models,admin,services,context_processors}.py`, `portal/club/tests/test_club.py`
- Modify: `portal/settings.py` (App, Context-Processor)

**Interfaces:**
- Produces:
  - `Club` (Singleton, `pk=1`): `name`, `short_name`, `allow_department_branding: bool = True`,
    `welcome_text`, `mail_sender_name`, `mail_footer`, `contact_email`, `place`, `website_url`, `privacy_url`,
    `imprint_url`, `branding_version: int`; Klassenmethode `Club.load() -> Club` (legt mit `name="Mein Verein"`,
    `short_name="Verein"` an, wenn nicht vorhanden).
  - Abstraktes `Branding`: `display_name`, `logo_light`, `logo_dark` (FileField unter `branding/`, null),
    `colors: JSONField = {}` (`{"light": {rolle: "#rrggbb"}, "dark": {...}}`), `pictogram` (FK `Pictogram`, null).
    `Club` und `Department` erben es; `Club` zusätzlich `app_icon` (FileField, null).
  - `Department(Branding)`: `name` (unique), `short_name`, `position`, `is_active`. Ordering `position, name`.
  - `Pictogram`: `name` (unique), `image` (FileField unter `branding/pictograms/`), `position`.
  - `services.active_departments() -> QuerySet[Department]`, `services.single_department() -> Department | None`
    (die eine aktive Abteilung, wenn es genau eine gibt), `services.is_multi_department() -> bool`.
  - Context-Processor `club.context_processors.club` → `club`, `multi_department`.

- [ ] **Step 1: Tests schreiben.**

```python
def test_load_creates_singleton(db):
    assert Club.load().pk == 1
    assert Club.load().name == "Mein Verein"
    assert Club.objects.count() == 1


def test_single_department_mode(db):
    turnen = Department.objects.create(name="Turnen")
    assert single_department() == turnen
    assert is_multi_department() is False
    Department.objects.create(name="Leichtathletik")
    assert single_department() is None
    assert is_multi_department() is True


def test_inactive_department_does_not_count(db):
    turnen = Department.objects.create(name="Turnen")
    Department.objects.create(name="Alt", is_active=False)
    assert single_department() == turnen


def test_context_processor(rf, db):
    ctx = club_context(rf.get("/"))
    assert ctx["club"].pk == 1 and ctx["multi_department"] is False
```

- [ ] **Step 2:** `uv run pytest portal/club` → FAIL (Modul fehlt).
- [ ] **Step 3: Modelle, Services, Context-Processor, Admin (`PortalAdmin`) und Migration umsetzen.** `Club.save()`
  erhöht `branding_version` nicht selbst; das macht Task 9.
- [ ] **Step 4:** `uv run pytest portal/club` → PASS.
- [ ] **Step 5: Commit.** `feat(club): Verein und Abteilungen`

### Task 3: Personen, Mitgliedschaften, Rollen, Vertreter

**Files:**
- Create: `portal/people/{__init__,apps,models,admin,services}.py`, `portal/people/tests/{conftest,test_models,test_memberships,test_roles}.py`

**Interfaces:**
- Consumes: `Department`, `audit.log/snapshot/diff`.
- Produces (Modelle in `portal/people/models.py`):
  - `Gender`: `"w"` weiblich, `"m"` männlich, `"d"` divers.
  - `Person`: `first_name`, `last_name` (blank erlaubt im Modell, Pflicht in Formularen), `birth_date` (null),
    `gender` (blank), `street`, `postal_code`, `city`, `country`, `email`, `phone`, `created_at`, `updated_at`;
    `display_name` (Property), `CORE_FIELDS = ("first_name","last_name","birth_date","gender")`,
    `CONTACT_FIELDS = ("street","postal_code","city","country","email","phone")`.
  - `ClubMembership`: `person` (OneToOne, `related_name="club_membership"`), `member_number` (CharField, null,
    unique), `joined_on`, `left_on` (null); `is_active(on: date | None = None) -> bool`.
  - `DepartmentMembership`: `person` (FK, `related_name="department_memberships"`), `department` (FK, PROTECT),
    `joined_on`, `left_on` (null); CheckConstraint `left_on >= joined_on`; `is_active(on=None) -> bool`.
  - `RoleKind`: `trainer` Übungsleiter, `department_head` Abteilungsleiter, `department_admin`
    Abteilungsadministrator, `club_head` Vereinsleiter, `club_admin` Vereinsadministrator.
    `DEPARTMENT_KINDS = {department_head, department_admin}`, `CLUB_KINDS = {club_head, club_admin}`.
  - `RoleAssignment`: `person` (FK, `related_name="role_assignments"`), `kind`, `department` (FK, null; bei
    `trainer` null = Übungsleiter des Vereins), `allows_self_approval: bool = False`, `created_at`.
    CheckConstraints: Vereinsrollen ohne Abteilung, Abteilungsrollen mit Abteilung, `allows_self_approval` nur bei
    `department_head`. Eindeutig je `(person, kind, department)` – zwei bedingte UniqueConstraints (mit und ohne
    Abteilung), weil SQLite NULL nicht vergleicht.
  - `Representation`: `representative` (FK Person, `related_name="representations"`), `represented` (FK Person,
    `related_name="representatives"`), `created_at`; eindeutig je Paar; CheckConstraint `representative != represented`.
- Produces (`portal/people/services.py`; alle mit `by: User | None` und Audit-Eintrag im Bereich `people`):
  - `class MembershipError(ValueError)` mit deutscher Meldung.
  - `create_person(data: dict[str, Any], by) -> Person`, `update_person(person, data, by, *, fields: tuple[str, ...]) -> Person`
  - `find_duplicates(first_name: str, last_name: str, birth_date: date | None) -> list[Person]` (genau, ohne
    Groß-/Kleinschreibung und umgebende Leerzeichen; ohne Geburtsdatum keine Treffer)
  - `join_club(person, joined_on, by, *, member_number: str | None = None) -> ClubMembership`
  - `leave_club(person, left_on, by) -> None`
  - `join_department(person, department, joined_on, by) -> DepartmentMembership`
  - `leave_department(membership, left_on, by) -> None`
  - `person_departments(person, on: date | None = None) -> list[Department]` (aktive Abteilungsmitgliedschaften)
  - `assign_role(person, kind, department, by, *, allows_self_approval=False) -> RoleAssignment`
  - `remove_role(assignment, by) -> None`
  - `link_representative(representative, represented, by) -> Representation`, `unlink_representative(rep, by) -> None`
  - `role_labels(person) -> list[str]`
  - `recipients(person) -> list[User]` – eigener aktiver Benutzer, sonst aktive Benutzer der Vertreter (Task 4
    liefert `person.user`; bis dahin `getattr(person, "user", None)`).

- [ ] **Step 1: Tests schreiben** (`conftest.py` mit Fixtures `person`, `turnen`, `athletics`, `admin_user`).

```python
def test_join_department_requires_club_membership(person, turnen):
    with pytest.raises(MembershipError, match="Vereinsmitglied"):
        join_department(person, turnen, date(2026, 1, 1), by=None)


def test_join_department_before_club_entry_fails(person, turnen):
    join_club(person, date(2026, 3, 1), by=None)
    with pytest.raises(MembershipError, match="vor dem Vereinseintritt"):
        join_department(person, turnen, date(2026, 2, 1), by=None)


def test_rejoin_creates_new_period(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    first = join_department(person, turnen, date(2021, 1, 1), by=None)
    leave_department(first, date(2023, 6, 30), by=None)
    join_department(person, turnen, date(2025, 1, 1), by=None)
    assert person.department_memberships.filter(department=turnen).count() == 2
    assert person_departments(person) == [turnen]
    assert person_departments(person, on=date(2024, 1, 1)) == []


def test_overlapping_period_rejected(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    with pytest.raises(MembershipError, match="überschneidet"):
        join_department(person, turnen, date(2022, 1, 1), by=None)


def test_leave_club_closes_periods_and_department_roles(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assign_role(person, RoleKind.CLUB_HEAD, None, by=None)
    leave_club(person, date(2026, 12, 31), by=None)
    assert person.department_memberships.get().left_on == date(2026, 12, 31)
    assert list(person.role_assignments.values_list("kind", flat=True)) == ["club_head"]


def test_role_constraints(person, turnen):
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.DEPARTMENT_HEAD, None, by=None)
    with pytest.raises(MembershipError):
        assign_role(person, RoleKind.TRAINER, turnen, by=None, allows_self_approval=True)


def test_non_member_may_hold_function_roles(person, turnen):
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    assert "Übungsleiter (Turnen)" in role_labels(person)


def test_representation_not_self(person):
    with pytest.raises(MembershipError):
        link_representative(person, person, by=None)


def test_find_duplicates(person):
    person.birth_date = date(2015, 5, 1)
    person.save()
    assert find_duplicates(" mia ", "MUSTER", date(2015, 5, 1)) == [person]
    assert find_duplicates("Mia", "Muster", None) == []


def test_changes_are_audited(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    assert AuditEntry.objects.filter(person_id=person.pk, action="club_join").exists()
```

  In `role_labels` erscheinen Abteilungsnamen nur, wenn `is_multi_department()`; sonst „Übungsleiter“. Ein
  Test dazu: bei nur einer Abteilung ist das Label `"Übungsleiter"`.
- [ ] **Step 2:** `uv run pytest portal/people` → FAIL.
- [ ] **Step 3: Modelle, Migration, Services, Admin umsetzen.** `assign_role` und `remove_role` mit
  `kind=club_admin` setzen zusätzlich `is_staff`/`is_superuser` am Benutzer der Person, wenn vorhanden (Task 4 ergänzt
  dasselbe beim Annehmen einer Einladung). 
- [ ] **Step 4:** `uv run pytest` → PASS.
- [ ] **Step 5: Commit.** `feat(people): Personen mit Vereins- und Abteilungsmitgliedschaft, Rollen und Vertretern`

### Task 4: Benutzer und Einladungen

**Files:**
- Create: `portal/accounts/**` (models, services, adapter, passkeys,
  devices, middleware, audit_signals, forms, views, urls, admin, management/commands/{bootstrap_admin,invite}.py,
  templates, tests)
- Modify: `portal/locale/de/LC_MESSAGES/django.po` (+ `.mo` neu kompilieren)

**Interfaces:**
- Consumes: `Person`, `RoleAssignment`, `RoleKind`.
- Produces:
  - `User`: `person` (OneToOne Person, CASCADE, `related_name="user"`), `email` (unique), `is_active`, `is_staff`,
    `is_superuser`, `date_joined`, `deactivated_at`, `deletion_notice_sent_at`. **Kein** `roles`-Feld, keine
    Namensfelder: `display_name`, `get_full_name`, `get_short_name` lesen aus der Person.
    `User.objects.create_user(email, password=None, *, person)`.
  - `Invitation`: `person` (FK), `email`, `token`, `invited_by`, `created_at`, `expires_at`, `accepted_at`, `user`.
  - `services.invite(person: Person, email: str, by: User | None, *, send: bool = True) -> Invitation` – lehnt ab
    (`InvitationError`), wenn die Person schon einen Benutzer hat oder die Adresse einem anderen Benutzer gehört.
  - `services.accept(invitation, request) -> User | None` – legt den `User` zur Person an, setzt `is_staff`/
    `is_superuser`, wenn die Person `club_admin` ist.
  - `services.ensure_initial_admin() -> Invitation | None` – wenn `PORTAL_INITIAL_ADMIN_EMAIL` gesetzt ist und es
    keine Person mit `club_admin` gibt: legt `Person(first_name="Vereinsadministrator")` mit Rolle `club_admin` an
    und lädt sie ein.
  - E-Mail ändern (erst bestätigen, dann gilt sie) mit Option „In die Kontaktdaten der Person übernehmen“ statt
    „Mitgliedsdaten“.
  - Löschen der Mitglieder-spezifischen Teile: `own_member_name`, `linked_members`, `sync_member`,
    `PendingLink`, `AccessOffer` entfallen.

- [ ] **Step 1: Übernommene Tests anpassen und ergänzen.**

```python
def test_invite_existing_person_creates_user_on_accept(client, person, rf):
    inv = invite(person, "anna@example.org", by=None)
    user = accept(inv, request_with_session(rf))
    assert user.person == person and user.email == "anna@example.org"


def test_invite_rejects_person_with_user(person_with_user):
    with pytest.raises(InvitationError, match="bereits einen Zugang"):
        invite(person_with_user, "neu@example.org", by=None)


def test_club_admin_gets_staff_on_accept(person, rf):
    assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
    user = accept(invite(person, "a@example.org", by=None), request_with_session(rf))
    assert user.is_staff and user.is_superuser


def test_initial_admin(settings, db):
    settings.INITIAL_ADMIN_EMAIL = "admin@example.org"
    inv = ensure_initial_admin()
    assert inv.person.role_assignments.get().kind == "club_admin"
    assert ensure_initial_admin() is None
```

- [ ] **Step 2:** `uv run pytest portal/accounts` → FAIL.
- [ ] **Step 3: Umbau umsetzen**, Migration `0001_initial`, `AUTH_USER_MODEL = "accounts.User"`. Mails nutzen
  `club.mail_sender_name` als Absendernamen (`"{name} <{DEFAULT_FROM_EMAIL}>"`) und `club.mail_footer`.
- [ ] **Step 4:** `uv run pytest` → PASS.
- [ ] **Step 5: Commit.** `feat(accounts): Benutzer als Rolle einer Person, Einladungen je Person`

### Task 5: Rechte-Modul

**Files:**
- Create: `portal/people/rights.py`, `portal/people/tests/test_rights.py`
- Modify: `portal/people/tests/conftest.py` – Fixtures `turnen`, `athletics`, `users: dict[str, User]` (Schlüssel
  wie unten, je mit Person und Benutzer), `child` (Abteilungsmitglied Turnen, vertreten von `parent`),
  `athletics_member`, `client_for(name) -> Client` (angemeldeter Client des Benutzers); Task 7 und 9 nutzen sie über
  ein gemeinsames `conftest.py` im Repo-Root.
- Modify: `portal/accounts/permissions.py` (nur noch `login_required`-Hilfen; `role_required` ersetzt durch
  `rights_required(check: Callable[[User], bool])`)

**Interfaces:**
- Consumes: Modelle aus Task 2–4.
- Produces (alle mit `user: User | AnonymousUser`; inaktive oder anonyme Benutzer haben keine Rechte):

| Funktion | Ergebnis |
|---|---|
| `person_of(user) -> Person \| None` | |
| `is_club_head(user)`, `is_club_admin(user)`, `is_club_manager(user) -> bool` | Manager = Leiter oder Administrator des Vereins |
| `led_departments(user) -> QuerySet[Department]` | alle bei Vereinsleiter, sonst eigene Abteilungsleitungen |
| `administered_departments(user) -> QuerySet[Department]` | alle bei Vereinsadministrator |
| `managed_departments(user) -> QuerySet[Department]` | Vereinigung beider |
| `department_persons(department) -> QuerySet[Person]` | aktive Abteilungsmitglieder, Rolleninhaber der Abteilung, deren Vertreter |
| `visible_persons(user) -> QuerySet[Person]` | Manager des Vereins: alle; sonst `department_persons` der verwalteten Abteilungen, dazu eigene und vertretene Person |
| `can_view_person(user, person) -> bool` | |
| `can_edit_core_data(user, person) -> bool` | nur Manager des Vereins |
| `can_edit_contact(user, person) -> bool` | Manager des Vereins, die Person selbst, ihre Vertreter |
| `can_manage_memberships(user) -> bool` | nur Manager des Vereins |
| `can_invite(user, person) -> bool` | Manager des Vereins; oder Person in `department_persons` einer verwalteten Abteilung |
| `assignable_roles(user, person) -> list[tuple[RoleKind, Department \| None]]` | Manager des Vereins: alle; Abteilungen: `trainer`, `department_head`, `department_admin` je verwalteter Abteilung, in der die Person zu `department_persons` gehört |
| `can_link_representation(user, representative, represented) -> bool` | Manager des Vereins; oder beide sichtbar und `represented` in `department_persons` einer verwalteten Abteilung |
| `can_edit_field_values(user, department) -> bool` | `department in managed_departments(user)` |
| `can_configure_department(user, department) -> bool` | Abteilungsadministrator der Abteilung oder Vereinsadministrator |
| `can_manage_departments(user) -> bool` | Manager des Vereins (anlegen, umbenennen, sortieren) |
| `can_edit_branding(user, department: Department \| None) -> bool` | `None`: Vereinsadministrator; sonst `can_configure_department` |
| `can_approve(user, department: Department \| None, subject: Person) -> bool` | siehe unten |
| `is_self_approval(user, subject) -> bool` | Person selbst oder deren Vertreter |

  `can_approve`: nur Leiter (Vereinsleiter oder Abteilungsleiter von `department`); Administratoren nie. Bei
  `is_self_approval` nur, wenn der Benutzer eine `department_head`-Rolle **dieser** Abteilung mit
  `allows_self_approval=True` hat; bei `department=None` (Vereinsveranstaltung) nie.

- [ ] **Step 1: Tests schreiben** – eine Matrix mit Personen `club_head`, `club_admin`, `turnen_head`,
  `turnen_admin`, `trainer`, `athletics_member`, `parent` (vertritt `child` in Turnen).

```python
@pytest.mark.parametrize(
    "who, expected",
    [("club_head", True), ("club_admin", True), ("turnen_head", False), ("turnen_admin", False), ("trainer", False)],
)
def test_can_edit_core_data(who, expected, users, child):
    assert can_edit_core_data(users[who], child) is expected


def test_department_cannot_see_foreign_person(users, athletics_member):
    assert not can_view_person(users["turnen_head"], athletics_member)
    assert athletics_member not in visible_persons(users["turnen_head"])


def test_parent_sees_and_edits_contact_of_child(users, child):
    assert can_view_person(users["parent"], child)
    assert can_edit_contact(users["parent"], child)
    assert not can_edit_core_data(users["parent"], child)


def test_assignable_roles_department_head(users, child, turnen):
    assert set(assignable_roles(users["turnen_head"], child)) == {
        (RoleKind.TRAINER, turnen),
        (RoleKind.DEPARTMENT_HEAD, turnen),
        (RoleKind.DEPARTMENT_ADMIN, turnen),
    }


def test_admins_never_approve(users, child, turnen):
    assert not can_approve(users["club_admin"], turnen, child)
    assert not can_approve(users["turnen_admin"], turnen, child)


def test_self_approval_needs_flag(users, turnen):
    head = users["turnen_head"].person
    assert not can_approve(users["turnen_head"], turnen, head)
    head.role_assignments.filter(kind="department_head").update(allows_self_approval=True)
    assert can_approve(users["turnen_head"], turnen, head)
    assert not can_approve(users["turnen_head"], None, head)


def test_club_head_approves_any_department_but_not_own_club_claim(users, turnen):
    assert can_approve(users["club_head"], turnen, users["trainer"].person)
    assert not can_approve(users["club_head"], None, users["club_head"].person)


def test_inactive_user_has_no_rights(users):
    users["club_admin"].is_active = False
    assert not is_club_admin(users["club_admin"])
```

- [ ] **Step 2:** `uv run pytest portal/people/tests/test_rights.py` → FAIL.
- [ ] **Step 3: `rights.py` umsetzen.** Querysets mit `distinct()`; keine Python-Schleifen über alle Personen.
- [ ] **Step 4:** PASS.
- [ ] **Step 5: Commit.** `feat(people): zentrales Rechte-Modul mit Bezug zu Abteilung und Verein`

### Task 6: Eigene Felder je Abteilung

**Files:**
- Create: `portal/people/fields.py`, `portal/people/tests/test_fields.py`
- Modify: `portal/people/models.py` (Modelle unten), `portal/people/admin.py`

**Interfaces:**
- Produces:
  - `FieldType`: `text`, `number`, `date`, `boolean`, `choice`, `multi_choice`.
  - `FieldDefinition`: `department` (FK, `related_name="fields"`), `key` (Slug, eindeutig je Abteilung, aus dem
    Namen erzeugt, unveränderlich), `label`, `type`, `unit` (blank, nur bei `number`), `required`, `self_editable`,
    `position`, `is_active`.
  - `FieldOption`: `field` (FK, `related_name="options"`), `label`, `position`. Reihenfolge = Ordnung für Bereiche.
  - `DepartmentProfile`: `person`, `department`, `values: JSONField = {}`; eindeutig je Paar; wird bei
    `join_department` angelegt (Task 3 ergänzen) und bleibt bei Austritt erhalten.
  - Gespeicherte Werte: Text als `str`, Zahl als `str` einer Dezimalzahl, Datum ISO, Ja/Nein `bool`, Auswahl Option-ID
    `int`, Mehrfachauswahl `list[int]`.
  - `fields.clean_value(field: FieldDefinition, raw: Any) -> Any` (wirft `ValidationError`)
  - `fields.set_values(profile, values: dict[str, Any], by, *, self_service: bool = False) -> None` – bei
    `self_service` werden Schlüssel nicht-`self_editable` Felder verworfen; Pflichtfelder nur bei Leitung/Verwaltung
    erzwungen; Audit mit `diff` der Anzeigewerte.
  - `fields.display_values(profile) -> list[tuple[str, str]]` – nur aktive Felder in Reihenfolge; unbekannte
    Option-IDs als „(gelöschter Wert)“.
  - `fields.form_for(department, *, self_service: bool) -> type[forms.Form]` – dynamisches Formular.

- [ ] **Step 1: Tests schreiben.**

```python
def test_number_with_unit_roundtrip(turnen_profile, weight_field):
    set_values(turnen_profile, {"gewicht": "42,5"}, by=None)
    assert display_values(turnen_profile) == [("Gewicht", "42,5 kg")]


def test_choice_rejects_foreign_option(level_field, other_option):
    with pytest.raises(ValidationError):
        clean_value(level_field, other_option.pk)


def test_deleted_option_shows_placeholder(turnen_profile, level_field):
    opt = level_field.options.first()
    set_values(turnen_profile, {"stufe": opt.pk}, by=None)
    opt.delete()
    assert display_values(turnen_profile) == [("Stufe", "(gelöschter Wert)")]
    set_values(turnen_profile, {"gewicht": "40"}, by=None)  # anderes Feld speicherbar


def test_self_service_ignores_locked_fields(turnen_profile, level_field):
    level_field.self_editable = False
    level_field.save()
    set_values(turnen_profile, {"stufe": level_field.options.first().pk}, by=None, self_service=True)
    assert "stufe" not in turnen_profile.values


def test_values_survive_rejoin(member_in_turnen, turnen):
    profile = DepartmentProfile.objects.get(person=member_in_turnen, department=turnen)
    set_values(profile, {"gewicht": "40"}, by=None)
    leave_department(member_in_turnen.department_memberships.get(), date(2026, 1, 31), by=None)
    join_department(member_in_turnen, turnen, date(2026, 6, 1), by=None)
    assert DepartmentProfile.objects.get(person=member_in_turnen, department=turnen).values == {"gewicht": "40"}
```

- [ ] **Step 2:** FAIL. **Step 3:** umsetzen, Migration. **Step 4:** PASS.
- [ ] **Step 5: Commit.** `feat(people): eigene Felder je Abteilung`

### Task 7: Personenverwaltung und „Meine Daten“

**Files:**
- Create: `portal/people/{forms,views,urls}.py`, `portal/people/templates/people/{person_list,person_detail,person_form,membership_form,role_form,representation_form,my_data,_field_values}.html`, `portal/people/templates/people/department_fields.html`, `portal/people/tests/test_views.py`

**Interfaces:**
- Consumes: Services aus Task 3, 6; Rechte aus Task 5; `accounts.services.invite`.
- Produces (URL-Namen):

| URL | Name | Recht |
|---|---|---|
| `/personen/` | `people:list` | `visible_persons` nicht leer bzw. Manager; Filter: Suche, Rolle, Abteilung (nur Mehrsparten) |
| `/personen/neu/` | `people:create` | `can_edit_core_data` (Manager des Vereins); prüft `find_duplicates` und zeigt Treffer mit „Diese Person öffnen“ |
| `/personen/<pk>/` | `people:detail` | `can_view_person`, sonst 404 |
| `/personen/<pk>/bearbeiten/` | `people:edit` | `can_edit_core_data`, sonst 403 |
| `/personen/<pk>/verein/` | `people:club_membership` | `can_manage_memberships` (Eintritt, Austritt, Nummer) |
| `/personen/<pk>/abteilungen/neu/`, `/personen/<pk>/abteilungen/<mid>/austritt/` | `people:department_join`, `people:department_leave` | `can_manage_memberships`; im Einspartenverein ohne Abteilungsfeld |
| `/personen/<pk>/rollen/neu/`, `/personen/<pk>/rollen/<rid>/entfernen/` | `people:role_add`, `people:role_remove` | Auswahl nur aus `assignable_roles`; Häkchen „darf eigene Abrechnungen und Nachweise freigeben“ nur bei `department_head` |
| `/personen/<pk>/vertreter/neu/`, `…/vertreter/<id>/entfernen/` | `people:representation_add`, `people:representation_remove` | `can_link_representation`; Auswahl nur aus `visible_persons` |
| `/personen/<pk>/einladen/` | `people:invite` | `can_invite` |
| `/personen/<pk>/felder/<dept_pk>/` | `people:field_values` | `can_edit_field_values` |
| `/abteilungen/<pk>/felder/` (+ neu, bearbeiten, Auswahlwerte, sortieren) | `people:department_fields` … | `can_configure_department` |
| `/meine-daten/` | `people:my_data` | angemeldet; eigene und vertretene Personen; Kontaktdaten und `self_editable` Felder bearbeitbar |

- Die Detailseite zeigt: Rumpf- und Kontaktdaten, Rollen (`role_labels`), Vereinsmitgliedschaft, Abteilungszeiträume
  (Historie), Feldwerte je sichtbarer Abteilung, Vertreter/Vertretene, Zugang (Einladung offen/angenommen), „Letzte
  Änderungen“ aus dem Protokoll (nur Manager). Hauptaktion: „Bearbeiten“ für Manager, sonst „Einladen“, wenn
  erlaubt; alles Weitere im Menü „Weitere Aktionen“.
- Navigation: „Personen“ (wenn `visible_persons` mehr als die eigene Person enthält oder Manager), „Meine Daten“.

- [ ] **Step 1: View-Tests schreiben.**

```python
def test_department_head_gets_404_for_foreign_person(client_for, athletics_member):
    assert client_for("turnen_head").get(reverse("people:detail", args=[athletics_member.pk])).status_code == 404


def test_department_head_cannot_edit_core_data(client_for, child):
    assert client_for("turnen_head").get(reverse("people:edit", args=[child.pk])).status_code == 403


def test_create_warns_about_duplicate(client_for, child):
    r = client_for("club_admin").post(
        reverse("people:create"),
        {"first_name": child.first_name, "last_name": child.last_name, "birth_date": child.birth_date.isoformat()},
    )
    assert "gibt es schon" in r.text and Person.objects.filter(last_name=child.last_name).count() == 1


def test_rejoin_overlap_shows_form_error(client_for, member_in_turnen, turnen):
    r = client_for("club_admin").post(
        reverse("people:department_join", args=[member_in_turnen.pk]),
        {"department": turnen.pk, "joined_on": "2026-01-01"},
    )
    assert r.status_code == 200 and "überschneidet" in r.text


def test_single_department_form_has_no_department_field(client_for, person_in_club, turnen):
    r = client_for("club_admin").get(reverse("people:department_join", args=[person_in_club.pk]))
    assert 'name="department"' not in r.text


def test_role_form_offers_only_assignable(client_for, child):
    r = client_for("turnen_head").get(reverse("people:role_add", args=[child.pk]))
    assert "Vereinsleiter" not in r.text and "Übungsleiter" in r.text


def test_my_data_parent_edits_child_contact_not_name(client_for, child):
    c = client_for("parent")
    c.post(reverse("people:my_data"), {"person": child.pk, "phone": "0151 1", "first_name": "Hack"})
    child.refresh_from_db()
    assert child.phone == "0151 1" and child.first_name != "Hack"
```

- [ ] **Step 2:** FAIL. **Step 3:** Formulare, Views (schlank, Logik in Services), Templates (DaisyUI,
  `layouts/page.html`) umsetzen. **Step 4:** PASS.
- [ ] **Step 5: Commit.** `feat(people): Personenverwaltung, Abteilungsfelder und Meine Daten`

### Task 8: CSV-Import

**Files:**
- Create: `portal/people/csv_import.py`, `portal/people/templates/people/import_{upload,mapping,preview,done}.html`,
  `portal/people/tests/test_import.py`, `portal/people/tests/fixtures/{utf8_bom_semicolon,cp1252}.csv`
- Modify: `portal/people/{views,urls}.py`

**Interfaces:**
- Consumes: `find_duplicates`, `create_person`, `update_person`, `join_club`, `join_department`, `set_values`.
- Produces:
  - `read_csv(data: bytes) -> tuple[list[str], list[list[str]]]` – BOM entfernen, UTF-8, sonst cp1252; Trennzeichen
    per `csv.Sniffer` aus `;` und `,`.
  - `TARGETS`: Rumpf- und Kontaktfelder, `member_number`, `club_joined_on`, `departments` (Namen durch Komma
    getrennt), `field:<dept_pk>:<key>` für jedes aktive Abteilungsfeld.
  - `plan_import(headers, rows, mapping: dict[int, str]) -> ImportPlan` mit `creates`, `updates`, `errors:
    list[tuple[int, str]]` (Zeilennummer, Meldung). Zuordnung zu bestehenden Personen: erst `member_number`, dann
    `find_duplicates`; gleiche Person mehrfach in der Datei → eine Person, Meldung als Hinweis.
  - `apply_import(plan, by) -> ImportResult` in einer Transaktion; Abteilungseintritt mit `club_joined_on` oder heute.
  - URL `/personen/import/` (`people:import`), nur `can_manage_memberships`. Zuordnung schlägt Spalten nach ähnlichen
    Überschriften vor („Vorname“ → `first_name`, „Mitgliedsnummer“ → `member_number`, Feldnamen der Abteilungen).
  - Ausdrücklich **keine** Datumsformat-Ratespiele: `TT.MM.JJJJ` und ISO.

- [ ] **Step 1: Tests schreiben.**

```python
def test_reads_bom_semicolon_utf8():
    headers, rows = read_csv(FIXTURES.joinpath("utf8_bom_semicolon.csv").read_bytes())
    assert headers[0] == "Vorname" and rows[0][1] == "Müller"


def test_reads_cp1252():
    _, rows = read_csv(FIXTURES.joinpath("cp1252.csv").read_bytes())
    assert rows[0][1] == "Jäger"


def test_duplicate_rows_merge(db, turnen):
    headers, rows = ["Vorname", "Nachname", "Geburtsdatum"], [["Mia", "Muster", "01.05.2015"]] * 2
    plan = plan_import(headers, rows, {0: "first_name", 1: "last_name", 2: "birth_date"})
    assert len(plan.creates) == 1
    apply_import(plan, by=None)
    assert Person.objects.filter(last_name="Muster").count() == 1


def test_existing_person_updated_by_member_number(member_in_turnen):
    number = member_in_turnen.club_membership.member_number
    plan = plan_import(
        ["Nr", "Nachname", "Telefon"], [[number, "Anders", "040 1"]], {0: "member_number", 1: "last_name", 2: "phone"}
    )
    assert plan.updates and not plan.creates
    apply_import(plan, by=None)
    member_in_turnen.refresh_from_db()
    assert member_in_turnen.phone == "040 1" and member_in_turnen.last_name == "Anders"
    assert AuditEntry.objects.filter(
        person_id=member_in_turnen.pk, action="person_update", description__contains="Import"
    ).exists()


def test_invalid_date_reported_with_row(db):
    plan = plan_import(
        ["Vorname", "Nachname", "Geburtsdatum"],
        [["A", "B", "31.02.2015"]],
        {0: "first_name", 1: "last_name", 2: "birth_date"},
    )
    assert plan.errors == [(2, "Geburtsdatum „31.02.2015“ ist kein gültiges Datum.")]


def test_unknown_department_reported(db, turnen):
    plan = plan_import(
        ["Vorname", "Nachname", "Abteilungen"],
        [["A", "B", "Schach"]],
        {0: "first_name", 1: "last_name", 2: "departments"},
    )
    assert "Abteilung „Schach“ gibt es nicht." in plan.errors[0][1]
```

  (Zeilennummern zählen ab 1 inklusive Kopfzeile.)
- [ ] **Step 2:** FAIL. **Step 3:** umsetzen; der Ablauf hält das Hochgeladene in der Sitzung (höchstens 2 MB).
  **Step 4:** PASS.
- [ ] **Step 5: Commit.** `feat(people): CSV-Import von Personen mit Mitgliedschaften und Feldern`

### Task 9: Branding und Vereinseinstellungen

**Files:**
- Create: `portal/club/{branding,images,forms,views,urls}.py`, `portal/club/templatetags/branding.py`,
  `portal/club/templates/club/{settings_general,settings_appearance,department_list,department_form,department_branding,pictograms}.html`,
  `portal/club/tests/{test_branding,test_images,test_views}.py`, `portal/static/js/color-preview.js`
- Modify: `portal/templates/base.html`, `base_entrance.html`, `base_document.html`, `layouts/page.html`,
  `email/base.html`, `core/manifest.webmanifest`, `core/views.py` (Manifest-Icons)

**Interfaces:**
- Produces:
  - `branding.COLOR_ROLES = ("primary", "secondary", "accent", "neutral", "base-100", "base-200", "base-300", "base-content")`.
  - `branding.contrast_ratio(a: str, b: str) -> float` (WCAG 2.1).
  - `branding.content_color(hex: str) -> str` – `#000000` oder `#ffffff`, je nachdem, was mehr Kontrast hat.
  - `branding.contrast_warnings(colors: dict[str, dict[str, str]]) -> list[str]` – Warnung, wenn eine der vier
    Farbrollen mit ihrer `content_color` unter 4,5 liegt oder `base-content` auf `base-100` unter 4,5.
  - `branding.css_for(department: Department | None) -> str` – Verein: `[data-theme="portal-light"]{--color-primary:…;--color-primary-content:…}` und
    `[data-theme="portal-dark"]{…}`; Abteilung: dieselben Variablen unter
    `[data-theme="portal-light"] .brand-dept-<pk>`. Nur gesetzte Rollen. Ist das Abteilungsbranding abgeschaltet:
    `"/* Abteilungsbranding ist ausgeschaltet. */"`.
  - `branding.effective(department: Department | None) -> Brand` (Dataclass: `name`, `logo_light_url`,
    `logo_dark_url`, `pictogram_url`, `css_url`, `css_class`) mit Rückfall auf den Verein für alles Ungesetzte und
    bei abgeschaltetem Abteilungsbranding.
  - `branding.bump_version() -> None` – erhöht `Club.branding_version` bei jeder Änderung an Branding von Verein
    oder Abteilung.
  - `images.normalize_upload(file: UploadedFile, *, max_px: int = 1024) -> ContentFile` – öffnet mit Pillow, lehnt
    alles ab, was kein PNG/JPEG/WebP ist (`ValidationError`), skaliert, speichert als PNG neu (entfernt Metadaten).
    **SVG wird nicht angenommen** (Festlegung: Neukodieren ist sicherer als Bereinigen).
  - `images.make_icons(source: bytes) -> dict[str, bytes]` mit Schlüsseln `favicon-32.png`, `apple-touch-icon.png`
    (180), `icon-192.png`, `icon-512.png`, `icon-maskable-512.png` (Motiv auf 80 % mit weißem Rand).
  - URLs: `/branding/verein.css`, `/branding/abteilung/<pk>.css`, `/branding/logo/<scope>/<variant>.png`
    (`scope` = `verein` oder Abteilungs-PK; `variant` = `light`/`dark`), `/branding/icons/<name>`,
    `/branding/piktogramme/<pk>.png`. Mit `?v=<branding_version>`: `Cache-Control: public, max-age=31536000, immutable`.
  - Seiten: `/verein/` (Allgemein: Name, Kurzname, Texte – Vereinsadministrator; Vereinsleiter lesend),
    `/verein/erscheinungsbild/` (Logos, App-Icon, Farben hell/dunkel mit Vorschau und Kontrastwarnungen, Schalter
    Abteilungsbranding – nur Vereinsadministrator), `/verein/abteilungen/` (`can_manage_departments`),
    `/verein/abteilungen/<pk>/erscheinungsbild/` (`can_edit_branding`; Hinweis, wenn der Verein es ausgeschaltet hat),
    `/verein/piktogramme/` (Vereinsadministrator).
  - Warnung unter „Verein“ und auf der Abteilungsseite: „In der Abteilung X kann nicht jede Abrechnung freigegeben
    werden.“ Funktion `club.services.approval_gaps() -> list[Department]`: nur wenn es keinen Vereinsleiter gibt,
    jede aktive Abteilung mit keinem Abteilungsleiter oder genau einem ohne `allows_self_approval`. Test:
    `test_approval_gaps` mit den Fällen kein Leiter → Lücke, ein Leiter ohne Häkchen → Lücke, mit Häkchen → keine,
    zwei Leiter → keine, Vereinsleiter vorhanden → keine.
  - Templatetag `{% brand department as brand %}`; `layouts/page.html` hat einen Block `brand_department`; ist er
    gesetzt, umschließt der Inhalt `<div class="{{ brand.css_class }}">` und lädt die Abteilungs-CSS. Navigation,
    Kopf, Anmeldung, App-Icon und Favicon nutzen immer `branding.effective(None)`.
  - Mails: `email/base.html` zeigt Logo (absolute URL mit `PORTAL_BASE_URL`), Namen und `mail_footer`; Mails mit
    Abteilungsbezug geben `department` in den Kontext (genutzt ab Etappe 2).

- [ ] **Step 1: Tests schreiben.**

```python
def test_contrast_ratio_black_white():
    assert round(contrast_ratio("#000000", "#ffffff"), 1) == 21.0


def test_content_color_picks_better():
    assert content_color("#1d4ed8") == "#ffffff" and content_color("#fde68a") == "#000000"


def test_contrast_warning_for_light_base_content():
    assert contrast_warnings({"light": {"base-100": "#ffffff", "base-content": "#dddddd"}})


def test_css_contains_only_set_roles(db):
    club = Club.load()
    club.colors = {"light": {"primary": "#123456"}}
    club.save()
    css = css_for(None)
    assert "--color-primary:#123456" in css and "--color-secondary" not in css


def test_department_branding_disabled_falls_back(db, turnen, png_bytes):
    turnen.colors = {"light": {"primary": "#ff0000"}}
    turnen.save()
    club = Club.load()
    club.allow_department_branding = False
    club.save()
    assert css_for(turnen).startswith("/* Abteilungsbranding ist ausgeschaltet.")
    assert effective(turnen).name == club.name
    turnen.refresh_from_db()
    assert turnen.colors["light"]["primary"] == "#ff0000"


def test_normalize_rejects_svg():
    with pytest.raises(ValidationError):
        normalize_upload(SimpleUploadedFile("x.svg", b"<svg onload='x'/>", "image/svg+xml"))


def test_make_icons_sizes(png_bytes):
    icons = make_icons(png_bytes)
    assert Image.open(BytesIO(icons["icon-512.png"])).size == (512, 512)


def test_css_view_cache_headers(client, db):
    r = client.get("/branding/verein.css?v=1")
    assert r["Content-Type"].startswith("text/css") and "immutable" in r["Cache-Control"]


def test_only_club_admin_edits_appearance(client_for):
    assert client_for("club_head").get("/verein/erscheinungsbild/").status_code == 403
    assert client_for("club_admin").get("/verein/erscheinungsbild/").status_code == 200


def test_page_has_no_inline_style(client_for):
    assert "style=" not in client_for("club_admin").get("/verein/erscheinungsbild/").text
```

- [ ] **Step 2:** FAIL. **Step 3:** umsetzen. Die Farbvorschau setzt Variablen per JavaScript aus
  `color-preview.js` (CSSOM `style.setProperty` ist mit CSP erlaubt). **Step 4:** PASS.
- [ ] **Step 5: Commit.** `feat(club): Branding und Texte für Verein und Abteilungen`

### Task 10: Benachrichtigungen

**Files:**
- Create: `portal/notifications/**` inkl. `management/commands/generate_vapid_keys.py`,
  `portal/static/js/push-notifications.js`, Tests
- Modify: Absender und Titel aus `Club`

**Interfaces:**
- Consumes: `people.services.recipients`, `Club.load()`.
- Produces: unverändert `notify(user, key, title, body, url, *, actions=())` und dazu
  `notify_person(person: Person, key: str, title: str, body: str, url: str, *, department: Department | None = None) -> None` –
  verteilt an `recipients(person)`, Schlüssel je Empfänger `f"{key}:{user.pk}"`, Titelpräfix
  `branding.effective(department).name` bei Mails.

- [ ] **Step 1: Test schreiben.**

```python
def test_notify_person_goes_to_representatives_without_own_user(child, parent_user, mailoutbox):
    notify_person(child, "test:1", "Hallo", "Text", "/")
    assert [m.to for m in mailoutbox] == [[parent_user.email]]


def test_notify_person_prefers_own_user(person_with_user, mailoutbox):
    notify_person(person_with_user, "test:2", "Hallo", "Text", "/")
    assert mailoutbox[0].to == [person_with_user.user.email]
```

- [ ] **Step 2:** FAIL. **Step 3:** umsetzen. **Step 4:** `uv run pytest portal/notifications` → PASS.
- [ ] **Step 5: Commit.** `feat(notifications): Push-Benachrichtigungen und Mail an Personen und Vertreter`

### Task 11: Hilfe, E2E, Doku

**Files:**
- Create (Gerüst übernehmen): `portal/help/**`; Kapitel `erste-schritte`, `zugang`, `meine-daten`, `personen`,
  `abteilungen`, `verein`, `benachrichtigungen`, `fragen`.
- Create: `portal/core/management/commands/seed_demo.py` (TSV Musterstadt: Abteilungen Leichtathletik und Turnen, je
  zwei Felder, 12 Personen mit allen Rollen, eine Vertretung), `e2e/{login,personen,verein,meine-daten,pages,visual}.spec.ts`,
  `e2e/fixtures/personen.csv`
- Create: `docs/ARCHITECTURE.md`, `docs/betrieb.md`, `docs/adr/0001-technische-grundlagen.md`,
  `0002-personen-und-rollen.md`, `0003-abteilungen-zeitraeume-und-felder.md`, `0004-rechte-mit-abteilungsbezug.md`,
  `0005-branding-zur-laufzeit.md`, `0006-eigene-freigabe-an-der-rolle.md`, `CLAUDE.md`, `README.md`
- Modify: `.claude/agents/*.md` (vereinsneutral, Begriffe), `e2e/global-setup.ts` (ruft `seed_demo` vor dem Login)

**Interfaces:**
- Consumes: alles Vorige.
- `ADR 0001` fasst die technischen Grundlagen in einer Tabelle zusammen (Thema → Entscheidung),
  damit spätere ADRs darauf verweisen können.
- `CLAUDE.md` beschreibt Arbeitsweise, Orchestrierung, Befehle und Regeln mit den Begriffen,
  Apps und dem Rechte-Modul; Abschnitt „Produktion“ sagt, dass es noch keinen Stack gibt.

- [ ] **Step 1: E2E-Specs schreiben.**
  - `login.spec.ts`: Einladung annehmen, Passwort setzen, abmelden, mit Mail-Code anmelden.
  - `personen.spec.ts`: Vereinsadministrator legt Person an (Dublettenhinweis sichtbar), Vereinseintritt,
    Abteilungseintritt, Rolle Übungsleiter, Einladung; Abteilungsleiter Turnen sieht die Person aus Leichtathletik nicht.
    CSV-Import mit `fixtures/personen.csv` bis „Fertig“.
  - `verein.spec.ts`: Farbe `primary` ändern → Button auf der Startseite hat die neue Farbe (computed style);
    Abteilungsbranding abschalten → Abteilungsseite zeigt Vereinsfarbe.
  - `meine-daten.spec.ts`: Elternteil ändert Telefon des Kindes.
  - `pages.spec.ts`: axe ohne Verstöße auf allen neuen Seiten, hell und dunkel.
  - `visual.spec.ts`: Referenzbilder Startseite, Personenliste, Person, Verein/Erscheinungsbild (Desktop/Handy,
    hell/dunkel).
- [ ] **Step 2: Lauf gegen das Image.** Docker starten (`pgrep dockerd || (nohup dockerd > /tmp/dockerd.log 2>&1 &)`),
  dann wie in `e2e/README.md`; Referenzbilder mit `--update-snapshots` erzeugen. Erwartet: alle grün.
- [ ] **Step 3: Hilfe-Kapitel und Doku schreiben**, Hilfe-Screenshots mit `npm run help:screenshots`. Begriffe
  und Rechte exakt wie in Spec Abschnitt 6.2; jedes Kapitel sagt, welche Rolle es betrifft.
- [ ] **Step 4: Gesamtprüfung.** `uv run ruff format --check . && uv run ruff check . && PORTAL_SECRET_KEY=ci uv run mypy portal && PORTAL_SECRET_KEY=ci uv run python manage.py makemigrations --check --dry-run && uv run pytest && uv run python scripts/check_neutral.py`
  → alles grün, `check_neutral` ohne Ausgabe.
- [ ] **Step 5: Commit.** `docs: Hilfe, Architektur, Betrieb und ADRs für das Fundament` (E2E separat: `test(e2e): Abläufe des Fundaments mit axe und Referenzbildern`)

---

## Nach Etappe 1

Push auf `claude/zealous-mendel-vgcrvq`, Draft-PR gegen `main` im Repo `sport-club-portal`, CI beobachten. Repository-
Einstellungen (GHCR, Renovate-App, Release-Workflow-Rechte) prüft der Maintainer; sie sind kein Teil dieses Plans.
