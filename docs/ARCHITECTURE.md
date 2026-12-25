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
                        └─ /data: portal.sqlite3, backups/, uploads/
                        ──▶ SMTP laut Vereinseinstellung (Einladungen, Anmeldecodes, Sicherheitshinweise)
```

## Module

| App | Inhalt | Stand |
|---|---|---|
| `portal.core` | App-Rahmen, Startseite, Bereiche und Menü (`areas.py`, [ADR 0020](adr/0020-bereiche.md)), Bausteine, PWA (Manifest, Service Worker), Healthcheck, Backup, Zeitplaner, Änderungsprotokoll (`AuditEntry`, bezogen auf `person_id`/`user_id`), technische Verwaltung (`PortalAdmin`) | vorhanden |
| `portal.club` | Verein (`Club`, genau ein Datensatz), Abteilungen, Piktogramme, Mail-Versand (`MailSettings` mit verschlüsseltem Passwort, Backend `mail.PortalEmailBackend`, [ADR 0007](adr/0007-einrichtung-und-mail-versand-im-portal.md)), Branding zur Laufzeit (`branding.py`), Bildprüfung (`images.py`), Einstellungsseiten unter „Verein“ | vorhanden |
| `portal.people` | Personen, Vereins- und Abteilungsmitgliedschaft, Rollen, Vertreter, eigene Felder je Abteilung, Rechte (`rights.py`), Services, CSV-Import, Personenverwaltung, „Meine Daten“, Demodaten (`seed_demo`) | vorhanden |
| `portal.accounts` | Benutzer (1:1 zur Person), Einladungen, Anmeldung mit allauth (Passkey, Passwort, Mail-Code), „Meine Anmeldung“, E-Mail-Adresse ändern, Einrichtung des Portals beim ersten Start (`setup.py`, `SetupCode`, Befehl `setup_code`, [ADR 0007](adr/0007-einrichtung-und-mail-versand-im-portal.md)) | vorhanden |
| `portal.notifications` | Push-Benachrichtigungen mit Mail als Ersatz, Empfänger über `people.services.recipients` | vorhanden |
| `portal.events` | Veranstaltungen, Zeitpläne und Termine, Zielgruppen, Teilnahme mit Warteliste und Angaben, Funktionen der Übungsleiter mit Vertretungen und Stunden, Ferien und Feiertage, „Termine“ mit Favoriten, Benachrichtigungen, Gäste, Schnellzugang, Kalender-Abo, Anhänge, Excel-Export ([ADR 0008](adr/0008-veranstalter-und-sichtbarkeit.md)–[0014](adr/0014-schnellzugang-kalender-anhaenge-export.md)) | vorhanden |
| `portal.billing` | Stundensätze, Abrechnungen mit Schnappschuss, Freigabe, PDF, CSV, Benachrichtigungen ([ADR 0015](adr/0015-uebungsleiterabrechnung.md)) | vorhanden |
| `portal.compliance` | Erklärungen und Nachweise der Übungsleiter, Einwilligungen: Vorlagen mit nummerierten Versionen, Abgaben, Nachweise mit Prüfung, Führungszeugnis-Vermerk, Einwilligungen mit Widerruf (auch über die Gast-Seite), Übersicht, Hinweise, Erinnerungen, Aufbewahrung ([ADR 0016](adr/0016-erklaerungen-und-nachweise.md), [0017](adr/0017-einwilligungen.md)) | vorhanden |
| `portal.shop` | Produkte mit Varianten, Bestellrunden, Sammel- und Einzelbestellungen, Bestätigen von Betrag und Zahlungsinformationen, Haken je Partner-Shop, Excel-Export, Benachrichtigungen ([ADR 0021](adr/0021-shop.md)) | vorhanden |
| `portal.membership` | Mitgliedsanträge (öffentlich und unter „Ich“) mit Entscheidung durch Vereinsleiter, Austritt nach Kündigungsregeln, Vereins- und Abteilungstarife, SEPA-Mandate mit verschlüsselten Bankdaten, Export ([ADR 0022](adr/0022-mitgliedschaft.md)) | vorhanden |
| `portal.privacy` | Auskunft als Seite, PDF und JSON, Vormerkung und Löschen von Personen mit Löschsperren, Volljährigkeit ([ADR 0018](adr/0018-datenschutz-auskunft-und-loeschen.md)) | vorhanden |
| `portal.help` | Hilfe im Portal: Kapitel je Rolle, Kontext-Links | vorhanden |

Die Modelle von `club` kennen keine Personen; `people` baut auf ihnen auf, `accounts` hängt an `people`, `notifications` nutzt
alle drei. Die Seiten unter „Verein“ prüfen ihre Rechte über `people.rights`.

`people` und `accounts` hängen gegenseitig voneinander ab: `accounts.User` verweist auf die Person, und `people` nutzt
die Services von `accounts` für Einladungen und Zugänge (Personenseite, Demodaten). Die technische Verwaltung löscht
keine Personen. Modelle und Services von `people` importieren `accounts` nur in Funktionen oder für Typen, damit die
Modelle sich nicht im Kreis laden.

Die Modelle und der Zeitplaner von `core` kennen die Fachbereiche nicht; Fach-Apps melden ihre Jobs selbst an
(`core.scheduler.register_daily`, `register_periodic`), Aktionen in Benachrichtigungen ebenso
(`notifications.services.register_action`). Die Seiten von `core` nutzen aber `club` (Name, App-Icon
und Branding für Startseite, Manifest, Service Worker) und `people.rights` (Ämter für Bereiche und Menü;
„Technik“ und Bausteine nur für Vereinsadministratoren). Künftige Fachbereiche hängen nur über Services und Modelle von `people` und `club` ab.

`events` baut auf `people`, `club`, `accounts`, `notifications` und `core` auf. `people`, `club` und `accounts` kennen
`events` nicht; `events` meldet sich in `EventsConfig.ready` an (Registrierungen statt Importe):
`club.services.register_deactivation_check` (Abteilung mit kommenden Terminen), `people.demo.register` (Demodaten),
`core.scheduler.register_periodic` und `register_daily` (Jobs), `people.rights.register_department_persons` (Gäste in der
Personenliste der Abteilung) und `notifications.services.register_action` (Knöpfe an
Push-Benachrichtigungen). Rechte mit Veranstalterbezug stehen in `people.rights`. Die Hilfe fragt `events` nur, wer
Übungsleiter ist.

`billing` baut auf `events`, `people`, `club`, `notifications` und `core` auf. `events` und `club` kennen `billing`
nicht; `billing` meldet sich in `BillingConfig.ready` an:

| Registrierung | Zweck |
|---|---|
| `events.trainers.register_function_check` | Funktion nur mit Satz |
| `events.locks.register_lock` | Sperre des Monats |
| `events.services.register_export` | Auskunft: Stundensätze, Abrechnungen |
| `events.services.register_participation_reference` | Veranstaltungen mit abgerechneten Teilnahmen nicht löschen |
| `events.services.register_function_usage` | Funktionen mit Sätzen nur deaktivieren |
| `events.guests.register_binding` | Personen mit Satz oder Abrechnung nie automatisch löschen |
| `people.demo.register` | Demodaten: Stundensätze (Phase 1), Einsätze und Abrechnungen (Phase 3) |
| `club.services.register_club_warning` | Warnung „niemand darf freigeben“ unter „Verein“ |
| `core.scheduler.register_periodic` | Erinnerungen |

`compliance` baut auf `billing`, `events`, `people`, `club`, `notifications` und `core` auf. Keine dieser Apps
importiert `compliance`. Die App meldet sich in `ComplianceConfig.ready` an:

| Registrierung | Zweck |
|---|---|
| `events.trainers.register_assign_hint` | Hinweis beim Einteilen: was fehlt |
| `billing.services.register_submit_hint` | Hinweis beim Einreichen |
| `people.services.register_my_data_section` | Abschnitt „Einwilligungen“ unter „Meine Daten“ |
| `events.guests.register_guest_page_section` | Abschnitt „Einwilligungen“ auf der Gast-Seite samt Verarbeitung |
| `events.services.register_export` | Auskunft: Tätigkeit, Erklärungen, Nachweise, Einwilligungen |
| `people.demo.register` | Demodaten: Vorlagen und Antworten |
| `core.scheduler.register_daily` | „zuletzt Übungsleiter am“, danach Löschjob |
| `core.scheduler.register_periodic` | Erinnerungen |

Für den Freibetrag liest `compliance` direkt aus `billing.services`. Menüpunkte melden die Apps über
`core.areas.register_menu` an (siehe „Bereiche und Navigation“).

`shop` baut auf `people`, `club`, `events` (Veranstalter-Segment, Familie), `notifications` und `core` auf. Nur
`privacy` importiert `shop`. Die App meldet sich in `ShopConfig.ready` an:

| Registrierung | Zweck |
|---|---|
| `core.areas.register_menu` | „Shop“ und „Meine Bestellungen“ in „Ich“, „Shop“ in Abteilung und Verein |
| `core.todo.register` | „Zu tun“: bezahlen, Beträge bestätigen, bestellen, ausgeben |
| `core.overview.register_figures` | Kennzahlen: offene Bestellrunden, unbezahlte Bestellungen und Einzelbestellungen |
| `people.demo.register` | Demodaten (Produkte, Bestellrunden, Bestellungen) |
| `core.scheduler.register_periodic` | abgelaufene Bestellrunden schließen |

`membership` baut auf `people`, `club`, `accounts`, `compliance`, `events` (Gäste), `notifications` und `core` auf.
Nur `privacy` importiert `membership`. Personen und Mitgliedschaften ändert sie nur über `people.services`,
Einwilligungen über `compliance.consents`, Einladungen über `accounts.services`. Die App meldet sich in
`MembershipConfig.ready` an:

| Registrierung | Zweck |
|---|---|
| `core.areas.register_menu` | „Mitgliedschaft“ in „Ich“ und im Verein |
| `core.todo.register` | „Zu tun“: Anträge, Austritte, Tarif prüfen, neue Bankverbindungen |
| `people.services.register_person_section` | Abschnitt „Tarif und SEPA-Mandat“ der Personenseite |
| `people.services.register_my_data_section` | Abschnitt „Bankverbindung“ unter „Meine Daten“ |
| `people.services.register_membership_change` | Austritte und Mandate folgen Änderungen außerhalb der Mitgliedschaft (`membership.sync`) |
| `core.scheduler.register_daily` | Mandate nach Vereinsaustritt beenden, Anträge aufräumen, Rolle Gast ab Eintritt beenden |
| `core.scheduler.register_periodic` | veraltete Zwischenstände des Antragsformulars aus den Sitzungen entfernen |
| `people.demo.register` | Demodaten (`membership.demo`): Tarife, Kündigungsregeln, Anträge, Austritt, Mandate |
| `membership.signals` (app-intern) | Mandate folgen dem Austritt (erklärt, Datum geändert, zurückgenommen) |

`people.services` ruft die angemeldeten Empfänger in der Transaktion seiner Änderungen an Mitgliedschaften auf. Auch die
technische Verwaltung ändert Austrittsdaten über diese Services.

`privacy` baut auf allen Fachbereichen auf. Keine bestehende App importiert `privacy`. Die App meldet sich in
`PrivacyConfig.ready` an:

| Registrierung | Zweck |
|---|---|
| `people.services.register_person_notes` | „Löschung am …“ bzw. „Löschung wartet …“ in Liste und Personenseite |
| `people.services.register_person_actions` | „Auskunft“ und „Person löschen“ unter „Weitere Aktionen“ |
| `people.services.register_person_filter` | Filter „Löschung vorgemerkt“ in der Personenliste |
| `people.services.register_my_data_section` | Abschnitt „Auskunft“ unter „Meine Daten“ |
| `privacy.holds.register_hold` | Löschsperren (eingebaut: Abrechnungen, offene Bestellungen, SEPA-Mandate) |
| `people.demo.register` | Demodaten: vorgemerkte Personen (Phase 5) |
| `core.scheduler.register_daily` | `jobs.daily` |
| `core.scheduler.register_periodic` | Vorankündigung zur Volljährigkeit |

## Bereiche und Navigation

Die Navigation folgt den Bereichen „Ich“, Abteilung (nur bei eigenem Amt) und „Verein“
([ADR 0020](adr/0020-bereiche.md)). In der Oberfläche gibt es dafür keinen Sammelbegriff.

| Baustein | Aufgabe |
|---|---|
| `core.areas.areas_for`, `current_area`, `switcher` | Bereiche eines Benutzers, Bereich der Seite, Einträge des Umschalters |
| `register_menu` | Jede App steuert in `AppConfig.ready` Punkte bei (`<app>/menu.py`), Reihenfolge über `Slot` |
| `Viewer`, `people.rights.offices` | Ämter einmal je Anfrage; Grundlage der Menürechte |
| `area_scoped`, `require_area` | Views mit Segment: Vereinsleitung ohne Amt in der Abteilung wird in den Verein mit Filter geleitet |
| `assign_area`, `WrongArea`, `core.middleware.AreaMiddleware` | Seiten zu einem Eintrag dem Veranstalter zuordnen; bei fremder Herkunft in den richtigen Bereich umleiten |
| `area_url`, `keep_origin`, `origin_query` | Links, Formularziele und Weiterleitungen bleiben im Bereich |
| `department_filter`, `club_filter` | Filter „Abteilung“ auf Seiten des Vereins |
| `core.context_processors.portal` | Bereich, Menü und Umschalter für die Templates |
| `core.todo` (`Todo`, `register`, `collect`), `areas.area_link` | Aufgaben für „Zu tun“; jede App meldet ihre in `ready()` an (`<app>/todo.py`). `Todo.organizer` nennt den Veranstalter für den Filter „Abteilung“ |
| `core.overview` (`Figure`, `register_figures`) | Kennzahlen der Übersichten, ebenfalls aus den Apps; Quelle: `FigureSource(area, viewer, department_filter)` mit dem Filter „Abteilung“ (sonst `None`) |
| `events.visibility.own_persons`, `events.family` | Familie (eigene und vertretene Personen) in „Ich“ |

Das Menü prüft die Rechte über `offices`, nicht über die Rechte-Funktionen der Apps. Wer diese ändert, ändert das Menü
mit; `test_menu_matches_app_rights` prüft die Gleichheit.

**„Zu tun“ und Übersichten:** Die Startseite zeigt die Aufgaben aller Bereiche, `uebersicht/<scope>/` die eines Bereichs
mit Kennzahlen und Schnellzugriffen. `core` kennt keine Fach-App. Jede Quelle prüft ihre Rechte selbst und braucht eine
feste Zahl Abfragen.

**Familie:** In „Ich“ stehen eigene und vertretene Personen zusammen. „Termine“ grenzt mit `?person=` ein (nur innerhalb
der Familie, sonst „Alle“), „Meine Daten“ hat Reiter je Person.

**URL-Schema:** `<scope>` ist `verein` oder die ID der Abteilung.

| Adresse | Bereich |
|---|---|
| `/`, `/termine/`, `/tagesplan/`, `/abrechnung/`, `/nachweise/`, `/meine-daten/`, `/zugang/…` | Ich |
| `/uebersicht/<scope>/` | laut Segment |
| `/personen/bereich/<scope>/`, `/veranstalter/<scope>/…`, `/abrechnungen/<scope>/…`, `/stundensaetze/<scope>/`, `/nachweise/uebersicht/<scope>/`, `/nachweise/pruefen/<scope>/`, `/vorlagen/<scope>/` | laut Segment |
| `/verein/…`, `/personen/neu/`, `/personen/import/`, `/personen/<id>/loeschen/`, `/bausteine/` | Verein |
| `/verein/abteilungen/<id>/erscheinungsbild/`, `/abteilungen/<id>/felder/…` | Abteilung, sonst Verein |
| Seiten zu einem Eintrag (`/personen/<id>/`, `/termine/<id>/`, `/veranstaltungen/<id>/` …) | Herkunft `?bereich=`, sonst Veranstalter des Eintrags |

Alte Adressen ohne Segment (`/personen/`, `/veranstaltungen/`, `/abrechnungen/`, `/stundensaetze/`, `/vorlagen/`,
`/nachweise/pruefen/`, `/nachweise/uebersicht/`) leiten weiter. Ein Bereich ohne Recht ergibt 404.

## Datenschutz

| Modul | Aufgabe |
|---|---|
| `lifecycle.py` | Grund für die Speicherung, Vormerkung (`DeletionSchedule`, `UndatedCarry`), Nachricht |
| `holds.py` | Löschsperren |
| `deletion.py` | Löschen auf Wunsch und nach Frist, Vorschau |
| `export.py`, `pdf.py` | Auskunft; die Teile anderer Apps kommen über `events.services.export_person`, Bestellungen direkt aus `shop.services.export_person`, Mitgliedschaft aus `membership.services.export_person` |
| `majority.py` | Vorankündigung und Ende der Vertretung |
| `display.py`, `views.py`, `rights.py` | Anzeige, Seiten, Rechte |

**Jobs:** Nachts löst `jobs.daily` in fester Reihenfolge die Vertretungen Volljähriger, passt dann die Vormerkungen an
(`lifecycle.refresh`) und löscht zuletzt Fällige (`deletion.run`). So wird niemand am selben Tag vorgemerkt und
gelöscht; ein Fehler in einem Schritt hält die folgenden nicht auf. `majority.announce_job` läuft zwischen 9 und 20 Uhr.
Seiten: `/auskunft/<id>/`, `/personen/<id>/loeschen/`.

## Erklärungen, Nachweise und Einwilligungen

| Modul | Aufgabe |
|---|---|
| `catalog.py` | Vorlagen und Versionen; beantwortete Versionen bleiben unverändert (`register_usage`) |
| `audience.py` | wer Übungsleiter ist und bis wann er es war |
| `status.py` | Stand je Person und Vorlage (`register_answers`) |
| `declarations.py` | Abgeben, auf Papier erfassen, löschen, wer für wen antwortet |
| `proofs.py` | Einreichen, erfassen, prüfen, Führungszeugnis-Vermerk, Anhänge, Prüfliste |
| `consents.py` | Einwilligen, ablehnen, widerrufen, auf Papier erfassen, Gast-Seite, Stand |
| `rights.py` | wer Vorlagen pflegt, wer prüft, wer Einwilligungen auf Papier erfasst (über `people.rights`) |
| `overview.py` | Übersicht je Veranstalter |
| `hints.py` | Hinweise beim Einteilen und Einreichen |
| `notices.py` | Benachrichtigungen und Erinnerungen |
| `retention.py` | Aufbewahrungsfristen |

**Jobs:** Nachts (nach dem Backup) hält `audience.record_activity` je Person „zuletzt Übungsleiter am“ fest, danach
löscht `retention.daily` Abgelaufenes. `notices.daily` läuft im Zeitplaner zwischen 9 und 20 Uhr (einmal am Tag),
`notices.weekly` montags an die Prüfer, `notices.coming_of_age` zum 18. Geburtstag. Seiten: `/nachweise/`,
`/nachweise/pruefen/<scope>/`, `/nachweise/uebersicht/<scope>/`, `/vorlagen/<scope>/`, dazu Einwilligungsseiten je Person und Vorlage.

## Abrechnung

| Modul | Aufgabe |
|---|---|
| `rates.py` | Stundensätze, Prüfung „Funktion nur mit Satz“ |
| `services.py` | Monate, Einreichen, Freigeben, Zurückgeben, Zurückziehen, Sperre, Frist, Freibetrag |
| `rights.py` | wer sieht, einreicht, freigibt und Sätze pflegt (über `people.rights`) |
| `review.py` | Prüfansicht mit Markierungen |
| `pdf.py`, `export.py` | PDF und CSV, beim Abruf erzeugt |
| `notices.py` | Benachrichtigungen und Erinnerungen |

**Jobs:** `notices.notify_open_months` und `notify_deadlines` laufen im Zeitplaner und senden am Ersten eines Monats ab
9 Uhr. Seiten: `/abrechnung/`, `/abrechnungen/<scope>/`, `/stundensaetze/<scope>/`.

## Shop

| Modul | Aufgabe |
|---|---|
| `catalog.py` | Produkte, Bestellrunden, Einstellungen je Eigentümer |
| `services.py` | Bestellen, Stornieren, Bestätigen, Haken, Stand, Auskunft |
| `rights.py` | wer verwaltet, für wen man bestellt, wer Bestellungen sieht (über `people.rights`) |
| `images.py` | Produktbilder prüfen, speichern, ausliefern |
| `export.py` | Excel-Export für Bestellrunde und offene Einzelbestellungen |
| `notices.py` | Benachrichtigungen |

**Jobs:** Alle 5 Minuten schließt `catalog.close_due_rounds` abgelaufene Bestellrunden. Seiten: `/shop/…` unter „Ich“,
die Verwaltung mit Veranstalter-Segment.

## Mitgliedschaft

| Modul | Aufgabe |
|---|---|
| `services.py` | Anträge stellen, bestätigen, entscheiden, Doppelungen, Auskunft |
| `apply_views.py`, `apply_forms.py` | Antragsformular in Schritten ohne JavaScript; Zwischenstand in der Sitzung, Bankdaten darin verschlüsselt |
| `resignation.py` | Kündigungsregeln anwenden, Austritt erklären, ändern, zurücknehmen |
| `tariffs.py` | Tarife, Kündigungsregeln, Alter für Tarife, Zuordnung, „Tarif prüfen“ |
| `mandates.py`, `mandates_validation.py` | SEPA-Mandate, Mandatsreferenz, IBAN- und BIC-Prüfung, Maske |
| `config.py` | Einstellungen, Gläubiger-ID, Mandatstext, Voraussetzungen |
| `rights.py` | wer sieht, entscheidet und für eine Person handelt (über `people.rights`) |
| `export.py` | Excel-Export „SEPA“ |
| `retention.py` | Anträge aufräumen |

Kontoinhaber und IBAN sind über `core.crypto` mit dem Geheimschlüssel verschlüsselt (auch vom SMTP-Passwort genutzt).
Seiten: `/mitglied-werden/` (ohne Anmeldung), `/mitgliedschaft/` unter „Ich“, `/verein/mitgliedschaft/…` im Verein.

## Veranstaltungen

Fachlogik liegt in Modulen der App, Views sind schlank:

| Modul | Aufgabe |
|---|---|
| `services.py` | Kataloge, Veranstaltungen, Zeitpläne, Termine, Zielgruppen |
| `schedules.py` | Termine aus Zeitplänen (Rhythmus, höchstens 12 Monate, Ortszeit über die Zeitumstellung) |
| `visibility.py` | Sichtbarkeit (einziger Weg zu Terminlisten, Favoriten, Terminseiten) |
| `targeting.py` | Zielgruppen, gebündelt über `MatchContext` |
| `registration.py`, `participants.py` | An- und Abmelden, Warteliste, Angaben, Ausnahmen, Termin leiten, Teilnehmerliste |
| `trainers.py` | Funktionen, Vertretungen, Stunden, Tagesplan |
| `closures.py` | Ferien und Feiertage, iCal-Import (`icalendar`), Abgleich mit den Terminen |
| `agenda.py` | Seite „Termine“ und Startseite; je Aufruf höchstens 300 eigene Termine berechnet, 100 gezeigt, 50 „Weitere Termine“, mit Hinweis beim Kürzen |
| `notices.py` | Benachrichtigungen |
| `guests.py` | Gäste: Eintragen, Anmeldelink mit Double-Opt-in, Gast-Seite, Löschen ([ADR 0013](adr/0013-gaeste-als-personen.md)) |
| `guest_mail.py` | einziger Weg für Mails an Gäste, mit Kalenderdatei |
| `calendar.py` | iCalendar für Gast-Mails und Kalender-Abo, Prüfung bei jedem Abruf |
| `quicklinks.py` | Codes und QR-Codes für den Schnellzugang |
| `attachments.py` | Anhänge: Prüfen, Speichern, Ausliefern, Löschen |
| `export.py` | Excel-Export für Termine und Veranstaltungen |
| `hooks.py`, `locks.py` | Haken und Sperren |

**Jobs:** Alle 5 Minuten löscht `guests.cleanup_unconfirmed` unbestätigte Gäste und Anmeldungen (älter als 24 Stunden),
nachts beendet `guests.cleanup` die Rolle Gast 90 Tage nach dem letzten Termin. Dazu kommen die Benachrichtigungen
(unten).

**Haken** (`hooks.connect`/`emit`): `guest_added`, `cancelled`, `uncancelled`, `changed`, `location_changed`, `promoted`, `off_target`,
`function_changed`, `handed_over`, `trainer_missing`, `closures_changed`. Sie feuern erst nach dem Commit
(`transaction.on_commit`): Zu zurückgerollten Änderungen geht keine Nachricht raus.

**Sperre:** `locks.register_lock(check)` – die Prüfung bekommt eine Teilnahme und liefert den Grund oder `None`.
Gesperrte Teilnahmen lassen keine Änderung an Funktion, Zeit und Stunden zu. Genutzt von der Abrechnung.

**Benachrichtigungen** gehen über `notify_person` bzw. `notify` mit dem Branding des Veranstalters:

- Sofort über die Haken. Wer selbst handelt, bekommt keine Nachricht.
- Alle 5 Minuten: „Anmeldung offen“ (nur Einzeltermine, auch von Hand ergänzte; frühestens 89 Tage vorher, ohne
  Öffnungszeit frühestens 60 Minuten nach dem Anlegen), Erinnerung etwa 24 Stunden vor dem Anmeldeschluss (ohne Schluss
  vor dem Beginn), Stunden bestätigen nach dem Ende, „Übungsleiter fehlt“ zwei Tage vorher. Abgemeldete bekommen keine
  Ankündigungen.
- „Leitung“ sind die Abteilungsleiter; hat eine Abteilung keinen, die Vereinsleiter. Administratoren bekommen diese
  Hinweise nicht.
- Schlüssel je Anlass und Termin (bei Nachrichten über eine Person auch je Person), damit nichts doppelt rausgeht, z. B.
  `registration_open:<termin>:<person>`, `deadline:…`, `confirm:…`, `trainer_missing:<termin>:<seit>`.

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
- Hochgeladene Bilder werden geprüft und neu kodiert; SVG wird nicht angenommen. Bei Anhängen werden Endung und Größe
  geprüft ([ADR 0014](adr/0014-schnellzugang-kalender-anhaenge-export.md)). Dateien liefert das Portal nur über Views
  aus, es gibt keine öffentliche Medien-URL.
- Ohne Anmeldung erreichbar ist außerdem das Antragsformular „Mitglied werden“ (nur wenn eingeschaltet; Bestätigung per
  Mail, Begrenzung je Anschluss, Honeypot).
- Ohne Anmeldung erreichbar sind über lange Zufallsschlüssel Einladungen, Anmeldelink, Gast-Seite, freigegebene Anhänge und
  Kalender-Abo.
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

Jede Etappe ist ein eigener Pull Request mit Tests, E2E, Hilfe, ADRs und Doku. Mit Etappe 5 ist das Portal bereit für
den produktiven Einsatz.

| Etappe | Inhalt | Stand |
|---|---|---|
| 1 | **Fundament:** Projektgerüst, CI/CD, Anmeldung und Einladungen, Personen und Rollen, Abteilungen mit Zeiträumen und Feldern, Vertreter, Rechte-Modul, Branding und Texte, Personenverwaltung mit CSV-Import, „Meine Daten“, Änderungsprotokoll, Push-Mechanik, Hilfe-Gerüst | ✅ |
| 2a | Veranstaltungen und Termine, Zielgruppen, Teilnahme, Übungsleiter und Stunden, Favoriten, Ferien und Feiertage, Benachrichtigungen | ✅ |
| 2b | Gäste, Schnellzugang, Kalender-Abo, Anhänge, Export | ✅ |
| 3 | Übungsleiterabrechnung mit neuem PDF | ✅ |
| 4a | Erklärungen und Nachweise | ✅ |
| 4b | Einwilligungen | ✅ |
| 5 | Datenschutz vollständig (Auskunft, Löschjobs, Volljährigkeit), Abschluss von Hilfe und Betriebsdoku | ✅ |

Danach, als eigener Schritt mit Freigabe des Maintainers: Produktions-Stack und Inbetriebnahme beim Verein.
