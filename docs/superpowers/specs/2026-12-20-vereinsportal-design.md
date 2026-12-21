# Vereinsportal für Ein- und Mehrspartenvereine – Design

- Datum: 2026-12-20
- Status: Entwurf, abgestimmt mit dem Maintainer im Gespräch

## 1. Absicht und Warum

Ein Verein mit mehreren Abteilungen will **ein Portal für den ganzen Verein** betreiben: Mitglieder, Übungsleiter,
Eltern und Vereinsleitung arbeiten darin mit Terminen, Teilnahme, Abrechnung und Nachweisen. Auch **andere Vereine**
sollen es betreiben können. Dafür entsteht im Repo `tlandsberger/sport-club-portal` ein vereinsneutrales Portal, das
Ein- und Mehrspartenvereine bedient.

Das Datenmodell trennt nicht Benutzer, Mitglieder und Gäste, sondern kennt **Personen**, deren Datenprofil durch
**Rollen** erweitert wird.

Erfolg heißt: Ein Verein kann mit allen Abteilungen im Portal arbeiten, und ein anderer Verein kann es nur über
Konfiguration im Portal (Branding, Abteilungen, Felder, Texte) für sich einrichten.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**

- Funktionen für Veranstaltungen, Teilnahme, Abrechnung, Nachweise und Datenschutz (Abschnitte 8 bis 11).
- Code ohne jeden Vereins- oder Sportart-Bezug. Name, Logos, Farben, Piktogramme, Texte, Absender und Ort kommen aus der
  Konfiguration im Portal.
- Personen mit Rollen (Abschnitt 5), Abteilungen mit Mitgliedschaftszeiträumen und eigenen Feldern.
- Branding je Verein und optional je Abteilung.
- Neues, kompaktes Abrechnungs-PDF.

**Nicht-Ziele**

- **Keine Datenmigration** aus anderen Systemen. Das Portal startet mit leerer Datenbank.
- **Mehrere Vereine in einer Installation (Mandantenfähigkeit).** Es gilt: eine Installation pro Verein.
- **Mitgelieferte Sportart-Vorlagen** (z. B. Stufen oder Wettkampfklassen). Vorlagen für verschiedene Sportarten kommen später.
- KI-Assistent.

**Anti-Ziele** (wäre ein Fehlschlag, auch wenn es technisch läuft)

- Vereins- oder sportartspezifische Werte im Code, etwa Vereinsnamen, Sportarten, Stufenbezeichnungen oder feste Abteilungsnamen.
- Ein Einspartenverein muss sich durch Abteilungsauswahlen klicken, die für ihn sinnlos sind.
- Administratoren können Freigaben erteilen.
- Die App wechselt für eine Person in mehreren Abteilungen bei jedem Klick ihr Aussehen.

## 3. Rahmenbedingungen

- **Technik:** Django mit serverseitigem Rendering, Tailwind CSS + DaisyUI, htmx, PWA,
  django-allauth (Passkey, Passwort, Mail-Code), SQLite, ein Container, Zeitplaner im Prozess, fpdf2, Web Push (VAPID).
- **Sicherheit:** CSP ohne Inline-Skripte und -Styles, keine externen CDNs oder Schriften. Das gilt auch für
  konfigurierbare Farben (Abschnitt 7).
- **Qualität:** ruff, mypy, pytest, Playwright-E2E mit axe (WCAG AA) und Screenshot-Vergleich, Conventional Commits,
  Renovate, wöchentliches Release mit Image `ghcr.io/tlandsberger/sport-club-portal`.
- **Sprache:** Oberfläche und Doku auf Deutsch in Du-Form, Code-Bezeichner englisch.
- **Konfiguration der Installation** (Geheimnisse, Mail-Server, Basis-URL, VAPID) weiter über
  `PORTAL_*`-Umgebungsvariablen. **Vereinsinhalte** (Branding, Texte, Abteilungen, Felder, Fristen mit fachlichem
  Bezug) stellt man im Portal ein.
- **Betrieb:** Ein Container mit Volume. Der Produktions-Stack kommt später als eigener Schritt, den der Maintainer
  freigibt.

## 4. Gewählter Weg (Approaches)

Betrachtet wurden drei Wege:

| Weg | Beschreibung | Abwägung |
|---|---|---|
| A | Fachbereiche zuerst auf einem einfachen Datenmodell bauen und Personen, Rollen und Abteilungen später nachrüsten | Schnell sichtbare Ergebnisse. Aber Personen, Rollen und Abteilungen ändern das Fundament aller Apps; fast jede Datei wird angefasst, alte Annahmen bleiben leicht unbemerkt. |
| **B** | **Fundament zuerst, Fachbereiche in Etappen** | Sauberes Fundament, Fachlogik entsteht auf dem fertigen Kern. Funktionen fehlen, bis die letzte Etappe fertig ist. |
| C | Alles in einem Zug bauen, ohne Etappen | Viel Aufwand ohne Zwischenstände; die Fachlogik (Warteliste, Vertretungen, Rhythmen, Sperren, Fristen) müsste in einem Zug stimmen. |

**Gewählt: B.**

- **Zuerst entsteht das Fundament:** CI, Docker, Release, Renovate, Tailwind/DaisyUI-Aufbau, PWA, Zeitplaner, Backup
  (auch vor Migrationen), Änderungsprotokoll-Mechanik, allauth-Anpassungen, Push-Mechanik, Hilfe-Gerüst und
  E2E-Gerüst.
- **Der Kern** besteht aus Personen und Rollen, Abteilungen, Rechten und Branding.
- Danach folgen die **Fachbereiche in Etappen** (Abschnitt 12).

## 5. Personen und Rollen

### 5.1 Person

Die Person ist die Basis für alle, die das Portal kennt. Rumpfdaten:

- Vorname, Nachname, Geburtsdatum, Geschlecht
- Anschrift: Straße, PLZ, Ort, Land
- E-Mail, Telefon

Nur Name ist Pflicht. Was eine Rolle zwingend braucht (Mitglied: Geburtsdatum, Benutzer: E-Mail), prüft die Rolle.

### 5.2 Rollen

Eine Person kann mehrere Rollen haben. Jede Rolle erweitert das Datenprofil in einer eigenen Tabelle, wo sie Daten
braucht. Rollen sind **feste Typen im Code**, keine frei definierbaren Daten.

| Rolle | Bezug | Zusätzliche Daten / Bedeutung |
|---|---|---|
| **Benutzer** | Verein | Login: Anmelde-E-Mail, Anmeldewege (allauth), Geräte, Push-Abos, Einladung. Nur per Einladung, keine Selbstregistrierung. |
| **Vereinsmitglied** | Verein | Mitgliedsnummer, Eintritt, Austritt. |
| **Abteilungsmitglied** | je Abteilung | Zeiträume mit Eintritt und Austritt, Werte der Abteilungsfelder (5.3). |
| **Übungsleiter** | je Abteilung bzw. Verein | Darf Übungsleiter-Rollen an Terminen übernehmen; Stundensätze; Erklärungen und Nachweise. |
| **Abteilungsleiter** | je Abteilung | Fachliche Leitung der Abteilung (Rechte in 6). |
| **Abteilungsadministrator** | je Abteilung | Verwaltung der Abteilung (Rechte in 6). |
| **Vereinsleiter** | Verein | Fachliche Leitung des Vereins und der Vereinsveranstaltungen. |
| **Vereinsadministrator** | Verein | Verwaltung des Vereins, Branding, technische Verwaltung. |
| **Vertreter** | je vertretener Person | Verknüpfung zur vertretenen Person (5.4). |
| **Gast** | Verein | Teilnahme an Veranstaltungen, die Gäste zulassen, ohne Login (5.5). |

Hinweise zu den Rollen:

- **„Mitglied“ ist zweigeteilt**, so wie vom Maintainer angeregt. Eine Person kann Vereinsmitglied ohne
  Abteilung sein. Umgekehrt setzt die Rolle Abteilungsmitglied die Vereinsmitgliedschaft voraus.
- **Austritt aus dem Verein** beendet alle offenen Abteilungszeiträume zum selben Datum, dazu alle Rollen mit Bezug
  auf eine Abteilung (Übungsleiter, Abteilungsleiter, Abteilungsadministrator). Übungsleiter-, Leiter- und
  Administratorrollen des Vereins bleiben, bis jemand sie entzieht.
- **Nicht-Mitglieder** dürfen Übungsleiter, Leiter oder Administrator sein (z. B. externe Trainer).
- **Abhängige Rollen:** Benutzer und Vertreter halten eine Person nicht allein im Portal. Sie bleiben nur, solange die
  Person eine andere Rolle hat bzw. eine noch vertretene Person.
- **Übungsleiter beim Verein:** Damit Vereinsveranstaltungen Übungsleiter haben können, gibt es die Rolle auch mit
  Bezug „Verein“. *(Festlegung des Builders, siehe 13.)*

### 5.3 Abteilungsmitgliedschaft und eigene Felder

- **Zeiträume:** eine Zeile je Abteilung und Zeitraum (Eintritt, Austritt optional).
  - Aktiv ist, wer einen offenen Zeitraum hat oder dessen Austritt in der Zukunft liegt.
  - Ein **Wiedereintritt** legt einen neuen Zeitraum an. Die alten bleiben als Historie stehen.
  - Zeiträume einer Person in derselben Abteilung dürfen sich nicht überschneiden.
- **Eigene Felder je Abteilung.** Echte eigene Tabellen je Abteilung wurden verworfen, weil jede neue Abteilung Code und
  Migrationen bräuchte. Stattdessen legen Abteilungsadministratoren die Felder ihrer Abteilung im Portal fest:
  - Name, Typ (Text, Zahl mit Einheit, Datum, Ja/Nein, Auswahlliste mit geordneten Werten), Pflicht ja/nein,
    Reihenfolge.
  - Wer das Feld pflegen darf: nur Leitung/Verwaltung, oder auch die Person selbst bzw. ihr Vertreter unter „Meine
    Daten“.
  - Die Werte hängen an der Person **je Abteilung**, nicht je Zeitraum. Sie bleiben bei Wiedereintritt erhalten.
    *(Festlegung des Builders.)*
  - Bei geordneten Auswahllisten (z. B. Niveaustufen) und Zahlenfeldern (z. B. Körpergröße) können Zielgruppen nach
    Bereichen filtern („ab … bis …“), bei Ja/Nein und ungeordneten Auswahllisten nach Werten.
  - Es werden **keine Vorlagen** mitgeliefert.
- **Interessen** sind kein eigenes Konzept, sondern ein Abteilungsfeld (Auswahlliste mit Mehrfachauswahl). *(Festlegung des Builders.)*

### 5.4 Vertreter

- Die Rolle Vertreter verknüpft eine Person mit einer **vertretenen Person** (m:n; ein Kind kann zwei Eltern haben,
  ein Elternteil mehrere Kinder).
- Ein Vertreter braucht ein Login, also zusätzlich die Rolle **Benutzer**.
- **Was ein Vertreter darf:** die Daten der vertretenen Person sehen und pflegen (soweit die Person es selbst dürfte),
  sie zu Terminen an- und abmelden, Stunden bestätigen und Abrechnungen einreichen (Kind als Co-Trainer). Er erhält
  ihre Benachrichtigungen und Kalender-Abos und kann für sie einen eigenen Zugang einrichten.
- **Ende mit Volljährigkeit:**
  - Einen Monat vorher bekommt der Vertreter eine Vorankündigung.
  - Ab dem 18. Geburtstag wird die Verknüpfung gelöst.
  - Bleibt der Person danach nur die Rolle Benutzer ohne Zweck, wird der Benutzer gelöscht.
  - Vertretungen Volljähriger (z. B. Betreuung) gibt es vorerst nicht.
- **Wird die vertretene Person aus einem anderen Grund gelöscht** (Austritt, Gast nach 90 Tagen), endet die
  Verknüpfung ebenso. Hat der Vertreter danach keine andere Rolle mehr, wird sein Login mit Mail gelöscht.

### 5.5 Gast

- Ein Gast ist eine Person mit der Rolle Gast. Er hat **kein Login** und erreicht seine Seite über einen persönlichen
  Link.
- **Eine Person für alle Teilnahmen:** Wer mehrmals zu Probetrainings kommt, bleibt dieselbe Person. Tritt sie ein,
  bekommt sie zusätzlich Vereinsmitglied und Abteilungsmitglied, ohne neue Erfassung. Die Rolle Gast endet dann nicht
  sofort, sondern nach der Frist.
- **Daten des Gastes:** Rumpfdaten der Person, dazu Heimatverein, Notfallkontakt, bei Minderjährigen
  Erziehungsberechtigte (als Freitext, da ohne Login) und der Zeitpunkt der Zustimmung zum Datenschutzhinweis. Sportart-Angaben
  wie Niveaustufe oder Körpergröße kommen aus den Abteilungsfeldern, die die Veranstaltung abfragt. *(Festlegung des
  Builders.)*
- **Anmeldewege:** Übungsleiter tragen ein, oder der Gast meldet sich über einen
  öffentlichen Link mit Double-Opt-in an. Spam-Schutz, Gast-Seite, Mails mit Kalenderdatei.
- Ein öffentlicher Anmeldelink legt **immer eine neue Gast-Person** an. Eine Zuordnung zu einer bestehenden Person über
  die E-Mail-Adresse wäre ein Datenleck. Übungsleiter und Leitung können Dubletten zusammenführen. *(Festlegung des
  Builders; das Zusammenführen kann später kommen.)*
- **Löschen nach 90 Tagen ohne Termin:** Die Rolle Gast endet 90 Tage nach dem letzten Termin der Person. War sie die
  letzte Rolle, wird die Person gelöscht.

### 5.6 Lebenszyklus und Löschen

Grundsatz: **Eine Person ohne tragende Rolle wird gelöscht.** Benutzer und Vertreter allein tragen nicht (5.2).
Die Fristen aus ADR 0015 gelten weiter:

- **Austritt aus dem Verein:** Die Daten der Person werden 3 Monate danach gelöscht, soweit keine andere Rolle sie hält.
- **Deaktivierter Benutzer** ohne andere Rolle: 3 Monate nach dem Deaktivieren gelöscht.
- **Gast:** 90 Tage ohne Termin, siehe 5.5.
- **Vertreter:** Die Verknüpfung endet mit der Volljährigkeit, siehe 5.4.
- **Änderungsprotokoll:** 1 Jahr.

Abrechnungen, Nachweise und Erklärungen folgen ihren eigenen Aufbewahrungsregeln.

## 6. Abteilungen und Rechte

### 6.1 Abteilungen

- Der Verein hat **eine oder mehrere Abteilungen**: Name, Kurzname, optionales Branding (Abschnitt 7).
- **Einspartenverein:** genau eine Abteilung. Die Oberfläche blendet dann Abteilungsauswahl, Abteilungsspalten und
  Abteilungsfilter aus und legt neue Daten automatisch in dieser Abteilung an. Wird eine zweite Abteilung angelegt,
  erscheint alles. Es gibt **keinen** Schalter „Ein-/Mehrsparten“.
- Abteilungen legen der Vereinsadministrator und der Vereinsleiter an.

### 6.2 Rechte

| | Personen anlegen, einladen, Rollen vergeben | Freigaben (Abrechnung, Nachweise) | Abteilungsfelder, Arten, Rollen am Termin, Einstellungen | Branding | Vereinseinstellungen, technische Verwaltung |
|---|---|---|---|---|---|
| Abteilungsleiter | ✔ eigene Abteilung | ✔ eigene Abteilung | – | – | – |
| Abteilungsadministrator | ✔ eigene Abteilung | ✘ | ✔ eigene Abteilung | ✔ eigene Abteilung | – |
| Vereinsleiter | ✔ | ✔ vereinsweit | – | – | – |
| Vereinsadministrator | ✔ | ✘ | ✔ | ✔ | ✔ |

- **Vereinsrollen umfassen die Abteilungsrollen:** Ein Vereinsleiter darf in jeder Abteilung alles, was ein
  Abteilungsleiter darf, inklusive Veranstaltungen verwalten und Teilnehmer sehen. Ein Vereinsadministrator darf in jeder
  Abteilung alles, was ein Abteilungsadministrator darf. Beide sehen alle Personen.
- **Was nur der Verein macht** (Vereinsleiter, Vereinsadministrator):
  - Personen anlegen und Rumpfdaten ändern.
  - Vereinsmitgliedschaft mit Eintritt, Austritt und Mitgliedsnummer.
  - **Abteilungsbeitritt und -austritt**, also die Zeiträume als Abteilungsmitglied.
  - Leiter- und Administratorrollen des Vereins vergeben.
- **Was Abteilungen machen** (Abteilungsleiter, Abteilungsadministrator), bei Personen der eigenen Abteilung:
  - Einladen (Rolle Benutzer).
  - Rollen der eigenen Abteilung vergeben und entziehen: Übungsleiter, Abteilungsleiter, Abteilungsadministrator.
  - Werte der Abteilungsfelder pflegen.
  - **Keine Rumpfdaten ändern** und keine Personen anlegen.
  - Ausnahme: Gäste ihrer Veranstaltungen tragen Übungsleiter und Leitung selbst ein, auch mit deren Daten.
  - Vertreter verknüpfen kann die Abteilung nur zwischen Personen, die es schon gibt. Eine neue Person für einen
    Elternteil legt der Verein an. *(Auslegung, siehe Hinweis an den Maintainer.)*
- **Personen der Abteilung** sind die Personen mit einer Rolle in dieser Abteilung (aktiver Zeitraum als
  Abteilungsmitglied, Übungsleiter, Leiter, Administrator), ihre Vertreter und Gäste ihrer Veranstaltungen.
  Abteilungsleiter und -administratoren sehen nur diese. Teilnehmer aus anderen Abteilungen sehen sie nur in der
  Teilnehmerliste ihrer Termine. *(Festlegung des Builders.)*
- **Dubletten vermeiden:** Beim Anlegen einer Person und beim CSV-Import prüft das Portal Vorname, Nachname und
  Geburtsdatum und bietet bei einem genauen Treffer die vorhandene Person an.
- **Keine Freigabe der eigenen Sachen, mit Ausnahme.**
  - Grundsätzlich gibt niemand seine eigene Abrechnung oder seinen eigenen Nachweis frei, auch nicht als Vertreter der
    betroffenen Person. Freigeben kann dann ein anderer Abteilungsleiter oder ein Vereinsleiter.
  - **Ausnahme an der Rolle Abteilungsleiter:** Die Rolle hat je Person und Abteilung die Einstellung „darf eigene
    Abrechnungen und Nachweise freigeben“, Standard aus. Gesetzt wird sie von dem, der die Rolle vergibt.
  - Ist die Einstellung an, sind eigene Freigaben in dieser Abteilung möglich. Die Freigabe bekommt einen
    Protokollvermerk „eigene Freigabe“ und steht so auch im PDF.
  - Das Vier-Augen-Prinzip einer Nachweis-Vorlage bleibt davon unberührt: Es braucht dann trotzdem eine zweite Person.
    *(Festlegung des Builders.)*
  - Vereinsleiter haben diese Einstellung nicht. Eigene Abrechnungen zu Vereinsveranstaltungen gibt ein anderer
    Vereinsleiter frei.
  - Kann niemand freigeben, zeigt das Portal das an der Abrechnung an, und unter „Verein“ steht eine Warnung.
- **Administratoren erteilen keine Freigaben**, auch nicht über die technische Verwaltung. Die Freigabe-Services
  prüfen die Leiterrolle, unabhängig davon, wer im Django-Admin angemeldet ist.
- **Übungsleiter** sehen Daten anderer Personen nur in der Teilnehmerliste eigener Termine.
- Geprüft wird immer auf dem Server, mit einem zentralen Rechte-Modul, das jede Prüfung mit Bezug
  (Verein / Abteilung X) beantwortet. Templates spiegeln das nur.

## 7. Branding und Texte

### 7.1 Verein

Unter „Verein“ stellt der Vereinsadministrator ein:

- **Name und Kurzname**, z. B. „TSV Musterstadt“ und „TSV“.
- **Logo** (für hell und optional dunkel) und quadratisches **App-Icon**, aus dem das Portal Favicon und PWA-Icons
  erzeugt (das Portal erzeugt sie beim Hochladen auf dem Server).
- **Farben** für die DaisyUI-Farbrollen (`primary`, `secondary`, `accent`, `neutral`, `base-*` …), je für hell und
  dunkel. Das Portal prüft den Kontrast nach WCAG AA und warnt bei zu wenig Kontrast.
- **Piktogramme:** eigene Bilder (SVG/PNG) mit Namen, die Veranstaltungsarten und Abteilungen zugeordnet werden können.
- **Texte:** Begrüßung auf der Startseite, Datenschutzhinweis, Impressum-Link, Datenschutzhinweis für Gäste,
  Fußzeilen in Mails, Mail-Absendername, Ort für das Abrechnungs-PDF, Kontakt für Rückfragen.
- **Schalter „Abteilungen dürfen eigenes Branding verwenden“.**

### 7.2 Abteilung

- Eine Abteilung kann **Anzeigenamen, Logo, Farben und Piktogramm** einstellen. Was sie nicht einstellt, übernimmt
  sie vom Verein.
- **Wo das Branding der Abteilung gilt:** auf allem, was zur Abteilung gehört. Das sind Seiten ihrer Veranstaltungen
  und Termine, Mails und Push-Benachrichtigungen dazu, das Abrechnungs-PDF und die Verwaltungsseiten der Abteilung.
- **Wo es nicht gilt:** Navigation, Startseite, Anmeldung, App-Icon und Favicon bleiben immer im Vereinsbranding.
- Ist der Schalter des Vereins aus, gilt überall das Vereinsbranding. Die Einstellungen der Abteilungen bleiben dabei
  gespeichert.

### 7.3 Technik

- **Farben zur Laufzeit:** Tailwind baut die Klassen weiter zur Build-Zeit. Die Werte der DaisyUI-Farbvariablen
  liefert das Portal als **eigene CSS-Datei** aus, etwa `/branding/verein.css` und `/branding/abteilung-<id>.css`, mit
  Versions-Parameter für das Caching. So bleibt die CSP ohne Inline-Styles. Eine Seite mit Abteilungsbezug bindet
  zusätzlich die Datei der Abteilung ein, die die Variablen in einem Container überschreibt.
- **Hochgeladene Bilder** werden geprüft (Typ, Größe), SVG wird bereinigt oder in PNG umgewandelt, damit kein Skript
  ins Portal gelangt. *(Festlegung des Builders; empfohlen: SVG nur bereinigt zulassen.)*
- **Begriffe der Oberfläche** („Übungsleiter“, „Abteilung“ …) bleiben fest im Code und in den Übersetzungen. Nur die
  oben genannten Texte sind konfigurierbar.

## 8. Veranstaltungen und Termine

Funktionen: Veranstaltungen, Arten,
Zeitpläne, Rhythmen, Termine, Zielgruppen (Vorgabe/Empfehlung, je Termin), Vorlagen, Teilnahme mit Rollen, Warteliste,
Vertretungen, Stunden bestätigen, Gäste, Schnellzugang per Code/QR, Anhänge, Excel-Export, Ferien und Feiertage,
Kalender-Abo, Veranstaltungen folgen.

Neu bzw. geändert:

- **Veranstalter:** Jede Veranstaltung gehört **genau einer Abteilung oder dem Verein**. Gemeinsame Trainings mehrerer
  Abteilungen haben eine veranstaltende Abteilung.
- **Wer Veranstaltungen verwaltet:**
  - Die einer Abteilung: deren Leiter und Administratoren.
  - Die des Vereins: Vereinsleiter und Vereinsadministratoren.
- **Zielgruppen:**
  - Bei Abteilungsveranstaltungen wählen sie standardmäßig aus den aktiven Mitgliedern der Abteilung. Sie können
    zusätzlich Mitglieder weiterer Abteilungen oder alle Vereinsmitglieder einschließen.
  - Bei Vereinsveranstaltungen wählen sie aus allen Vereinsmitgliedern.
  - Kriterien sind Alter, Geschlecht, Abteilung(en) und die filterbaren Abteilungsfelder (5.3). Sportart-Angaben wie Niveaustufen
    sind keine festen Kriterien, sondern Abteilungsfelder.
- **Je Abteilung bzw. je Verein** gibt es eigene Veranstaltungsarten, Rollen am Termin (Teilnehmer, Trainer …) und
  Zielgruppen-Vorlagen.
- **Ferien und Feiertage** gibt es vereinsweit und je Abteilung. Ein Zeitplan kann beide wählen.
- **Wer eine Rolle am Termin übernehmen darf**: Übungsleiter der veranstaltenden Abteilung
  (bzw. des Vereins) oder jedes Mitglied der Zielgruppe.
- **Teilnehmer** sind Personen, nicht mehr Mitglied *oder* Gast. Eine Teilnahme je Person und Termin.
- **Begriff:** In der Oberfläche heißen die Rollen am Termin weiter „Rolle“. Wo eine Verwechslung mit den Rollen
  einer Person droht, also in der Verwaltung, heißen sie „Rolle am Termin“. *(Festlegung des Builders.)*

## 9. Übungsleiterabrechnung

Funktionen: Stundensätze je Übungsleiter und Rolle mit „gültig ab“, „Rolle nur mit
Satz“, Stunden bestätigen und anpassen, eine Abrechnung je Übungsleiter und Monat, Frist, verspätet, eingereicht →
freigegeben/zurückgegeben, Korrektur nach Freigabe, CSV.

Neu bzw. geändert:

- **Je Abteilung bzw. Verein:** Stundensätze gelten je Übungsleiter, Rolle und Veranstalter. Eine Abrechnung gibt es
  je Übungsleiter, Monat und Veranstalter (Abteilung oder Verein), weil jeweils andere Leiter freigeben.
- **Freigabe:** Leiter des Veranstalters freigeben, Vereinsleiter immer. Die eigene nur mit der Einstellung an der
  Rolle Abteilungsleiter und Protokollvermerk (6.2). Administratoren geben nie frei.
- **Einreichen** kann der Übungsleiter selbst oder sein Vertreter. Die Abrechnung vermerkt, wer eingereicht hat.

### 9.1 Neues PDF

Das PDF dient nur der Dokumentation außerhalb des Portals: als Backup für den Verein und für die Unterlagen des
Übungsleiters.

- **Hochformat A4**, alle Rollen in einer Abrechnung, Platz effizient genutzt.
- **Kopf:** Logo und Name aus dem Branding des Veranstalters, Titel „Tätigkeitsnachweis Übungsleiter“, Verein und
  Abteilung, Abrechnungsmonat.
- **Angaben:**
  - Übungsleiter mit Mitgliedsnummer.
  - **Eingereicht von**, wenn jemand anderes eingereicht hat, mit Rolle (z. B. „Anna Muster (Vertreterin)“).
  - Eingereicht am, freigegeben am und von, bei eigener Freigabe mit Vermerk „eigene Freigabe“.
  - Hinweis „verspätet eingereicht“, wenn zutreffend.
- **Hinweis bei Korrektur**, gut sichtbar: „Korrigierte Abrechnung – ersetzt die Freigabe vom TT.MM.JJJJ“.
- **Übersicht:** je Rolle Stunden, Satz und Betrag, darunter die Summe. Bei mehreren Sätzen einer Rolle im Monat eine
  Zeile je Satz.
- **Einsätze:** eine Tabelle, chronologisch, Spalten **Datum · Zeit · Veranstaltung · Rolle**. Es gibt **keine
  Stundenspalte**; die Stunden stehen in der Übersicht.
- **Fuß:** Erstellungsdatum, Seite X von Y, Kontakt aus der Konfiguration.
- Läuft die Tabelle über mehrere Seiten, wiederholt sich der Tabellenkopf. Kopf und Übersicht stehen nur auf Seite 1.
- Es gibt **keine Unterschriftsfelder**: Die Freigabe ist im Portal protokolliert.

```
┌──────────────────────────────────────────────┐
│ [Logo] Tätigkeitsnachweis Übungsleiter       │
│ TSV Musterstadt · Turnen  November 2026     │
│ ⚠ Korrigierte Abrechnung – ersetzt Freigabe  │
│   vom 05.12.2026                             │
├──────────────────────────────────────────────┤
│ Anna Muster · Mitgl.-Nr. 1234                │
│ Eingereicht 02.12.2026 von Max Muster        │
│ (Vertreter) · Freigegeben 05.12.2026         │
│ von Erika Leiterin                           │
├──────────────────────────────────────────────┤
│ Rolle        Std.   Satz     Betrag          │
│ Trainer      12,0   15,00 €  180,00 €        │
│ Co-Trainer    4,5   10,00 €   45,00 €        │
│ Summe        16,5            225,00 €        │
├──────────────────────────────────────────────┤
│ Datum      Zeit         Veranstaltung  Rolle │
│ Di 03.11.  17:00–18:30  Training U12  Trainer│
│ …                                            │
├──────────────────────────────────────────────┤
│ Erstellt 05.12.2026 · Seite 1 von 1          │
└──────────────────────────────────────────────┘
```

## 10. Erklärungen und Nachweise

Funktionen: Vorlagen mit Textversionen, Erklärungen und Nachweise, Prüfung mit
Vier-Augen-Prinzip, Führungszeugnis-Vermerk, Erinnerungen und Aufbewahrung.

Neu bzw. geändert:

- **Anker ist die Person**, nicht das Mitglied.
- **Vorlagen** sind vereinsweit, z. B. Führungszeugnis und Ehrenkodex, oder je Abteilung, z. B. eine Trainerlizenz.
- **Wer betroffen ist:** Übungsleiter im Sinn der Vorlage sind Personen mit der Rolle Übungsleiter in der Abteilung
  bzw. im Verein, oder mit einer Übungsleiter-Rolle an einem Termin der letzten 12 Monate.
- **Prüfen:**
  - Nachweise zu vereinsweiten Vorlagen prüfen Vereinsleiter oder die Abteilungsleiter einer Abteilung, in der die Person
    Übungsleiter ist.
  - Nachweise zu Abteilungsvorlagen prüfen die Abteilungsleiter der Abteilung.
  - Administratoren prüfen nie. Eigene Nachweise gelten wie eigene Abrechnungen (6.2).
- **Keine mitgelieferten Vorlagen mit Inhalt.** Die Merkmale im Code (Führungszeugnis, Übungsleiterpauschale) bleiben,
  die Vorlagen legt der Verein an.
- Der **Freibetrag** für die Anzeige („bisher abgerechnet X € von Y €“) ist eine Vereinseinstellung und summiert über alle Abrechnungen der Person im Kalenderjahr, über alle Veranstalter.

## 11. Weitere Bereiche

- **Benachrichtigungen** wie ADR 0011:
  - Gehen an die Person bzw. an ihre Benutzer: an sie selbst, wenn sie ein Login hat, sonst an ihre Vertreter.
  - Gäste bekommen alles per Mail.
  - Absender und Branding je Veranstalter.
- **Datenschutz** wie ADR 0015:
  - Änderungsprotokoll mit Bezug auf die Person.
  - Auskunft als Seite und PDF für die eigene Person und die vertretenen Personen.
  - Löschfristen wie in 5.6.
- **Personenverwaltung:**
  - Liste mit Filtern nach Rolle und Abteilung.
  - CSV-Import von Personen (nur Verein) mit Vereins- und Abteilungsmitgliedschaft und Abteilungsfeldern (wie ADR 0009, aber
    generisch: Spaltenzuordnung im Import-Dialog).
  - Einladen.
  - E-Mail-Adresse ändern (ADR 0023).
- **„Meine Daten“:** eigene Person und vertretene Personen, Abteilungsfelder je nach Recht (5.3).
- **Hilfe** wie ADR 0016: Kapitel je Rolle, Kontexthilfe, Screenshots aus Playwright, vereinsneutral formuliert. Sie
  zeigt Beispieldaten eines fiktiven Mehrspartenvereins.
- **Technische Verwaltung** (Django-Admin) wie ADR 0035, nur für Vereinsadministratoren. Freigaben sind dort nicht
  möglich (6.2).
- **Erster Zugang:** `PORTAL_INITIAL_ADMIN_EMAIL` lädt den ersten Vereinsadministrator ein. Er richtet Verein,
  Branding und Abteilungen ein.
- **Testinstanz und Backups** wie ADR 0029/0034.

## 12. Etappen

Jede Etappe ist ein eigener PR mit Tests, E2E, Hilfe, ADRs und Doku. Das Portal ist erst nach Etappe 5 bereit für den
produktiven Einsatz.

1. **Fundament:**
   - Projektgerüst, CI/CD, Docker, Release, Renovate.
   - Anmeldung und Einladungen.
   - Personen und Rollen, Abteilungen mit Zeiträumen und Feldern, Vertreter.
   - Rechte-Modul, Branding und Texte.
   - Personenverwaltung mit CSV-Import, „Meine Daten“.
   - Änderungsprotokoll, Push-Mechanik und Hilfe-Gerüst.
2. **Veranstaltungen und Termine:** einschließlich Gäste, Schnellzugang, Kalender, Folgen, Anhänge, Export und Ferien.
3. **Übungsleiterabrechnung** mit neuem PDF.
4. **Erklärungen und Nachweise.**
5. **Datenschutz vollständig:** Auskunft, Löschjobs, Volljährigkeit, Gäste nach 90 Tagen. Dazu Abschluss der Hilfe
   und Doku für den Betrieb.

Danach, als eigener Schritt mit Freigabe des Maintainers: Produktions-Stack und Inbetriebnahme beim Verein.

## 13. Was der Builder entscheidet

- **Datenmodell im Detail:**
  - wie Rollen gespeichert werden (eine Tabelle je Rolle mit Daten oder eine Rollentabelle mit Bezug plus
    Profiltabellen)
  - Verhältnis Person ↔ Django-`User` (empfohlen: `User` als Rolle Benutzer, 1:1 zur Person)
- **Speicherung der Abteilungsfelder:** JSON am Abteilungsprofil oder Wert-Tabelle. Wichtig ist, dass Zielgruppen
  effizient filtern können.
- **Erzeugung der Icons und Farben** zur Laufzeit, Kontrastprüfung, Bereinigung von SVG.
- **ADR-Reihe** ab 0001, die die technischen Entscheidungen festhält.
- Die mit *(Festlegung des Builders)* markierten Punkte oben.
