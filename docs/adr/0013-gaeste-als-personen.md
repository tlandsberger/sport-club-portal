# 0013 – Gäste als Personen mit Anmeldelink und Gast-Seite

- Status: angenommen
- Datum: 2026-12-22

## Kontext

An Veranstaltungen nehmen auch Menschen ohne Mitgliedschaft teil. Sie brauchen Termine, Absagen und Nachrichten, sollen
aber keinen Zugang bekommen. Ihre Daten dürfen nicht länger liegen bleiben als nötig.

## Entscheidung

- Ein **Gast** ist eine Person mit der Rolle Gast (`RoleKind.GUEST`) beim Veranstalter (Abteilung oder Verein), **ohne
  Benutzer**. Gastdaten stehen in `GuestProfile` (1:1): Heimatverein, Notfallkontakt, Erziehungsberechtigte
  (Freitext), Zustimmung zum Datenschutzhinweis. Abgefragte Abteilungsfelder stehen im Abteilungsprofil des
  Veranstalters. Das Geburtsdatum ist Pflicht (Zielgruppen nach Alter, Minderjährige).
- Nur bei „Gäste willkommen“. Zielgruppen gelten nach Alter, Geschlecht und abgefragten Feldern, der Grundkreis
  ([0009](0009-zielgruppen-mit-abteilungsfeldern.md)) nicht. Gäste zählen zur Höchstzahl.
- **Zwei Wege:** Wer den Termin leitet, trägt ein (sofort angemeldet, als Ausnahme). Oder der **Anmeldelink** je
  Veranstaltung, neu erzeugbar: Jede Anmeldung legt eine **neue** Person an, nie eine Zuordnung zu vorhandenen, auch
  nicht bei gleicher E-Mail-Adresse.
- **Double-Opt-in:** Teilnahmen über den Link sind „unbestätigt“ und zählen nirgends mit (Plätze, Warteliste,
  Sichtbarkeit, Teilnehmerliste, Benachrichtigungen, Export, Kalender). Bestätigt wird nur per POST-Knopf, damit
  Mail-Scanner nichts bestätigen. Spam-Schutz: Honeypot, höchstens 10 Anmeldungen je IP-Adresse (gesalzener Hash) und
  Stunde. Ohne Datenschutzhinweis am Verein ist der Link nicht nutzbar.
- **Gast-Seite** unter einem Schlüssel je Gast statt Benutzer: Termine, Absagen, weitere Termine, eigene Daten,
  freigegebene Anhänge. Nachrichten gehen per Mail mit Kalenderdatei.
- **Sie gilt nur für aktuelle Gäste**: nur Teilnahmen bei Veranstaltern, bei denen die Person Gast ist.
  Sobald ihre Daten nicht mehr als Gastdaten gepflegt werden (Mitgliedschaft, Benutzer, offene Einladung, andere Rolle
  usw.), zeigt sie nur „Bitte melde dich im Portal an.“ ohne Daten und Aktionen.
- **Rechte:** Gäste einer Veranstaltung gehören für die Abteilung nur zur **Sicht** (`visible_persons`, Personenliste),
  nicht zum Einladen, zu Rollen oder Vertretern. Das bleibt dem Verein. Gastdaten ändern Leitung, Administration und
  wer einen Termin des Gastes leitet, nur solange die Person keinen anderen Bezug hat.
- **Löschen:** Unbestätigte Link-Gäste nach 24 Stunden. Unbestätigte Teilnahmen nach 24 Stunden auch bei Personen, die
  bleiben. Die Rolle Gast endet 90 Tage nach dem späteren von Rollenanlage und letztem Termin. Ohne
  weiteren Bezug wird die Person samt Änderungsprotokoll gelöscht, sonst nur Rolle und Gastdaten. Übrig bleibt ein
  Protokolleintrag ohne Namen.
- `people` erfährt über eine Registrierung von Gästen (`rights.register_department_persons`), ohne `events` zu
  importieren. Gäste werden nur über `events/guests.py` angelegt und geändert, Mails an sie gehen über
  `events/guest_mail.py`.

## Konsequenzen

- ➕ Teilnehmerliste, Warteliste und Export behandeln Gäste wie alle anderen.
- ➕ Kein Zugang, keine Passwörter für Menschen, die nur einmal kommen.
- ➖ Wer sich mehrfach über den Link anmeldet, erscheint als mehrere Personen.
- ➖ Wer den Link zur Gast-Seite kennt, sieht und ändert die Gastdaten.
- ➖ Soll ein Gast Übungsleiter werden, muss die Abteilung den Verein bitten.
- ➖ Treten Gäste ein, gehen Heimatverein und Notfallkontakt nach 90 Tagen verloren.
- ➖ Die Grenze je IP-Adresse wird nicht atomar geprüft; gleichzeitige Anfragen können sie knapp überschreiten.

## Verworfene Alternativen

- **Gäste als Benutzer:** Zugang und Anmeldung für einmalige Teilnahmen.
- **Link-Anmeldung vorhandenen Personen zuordnen:** Wer eine fremde E-Mail-Adresse kennt, könnte Daten anderer erreichen.
- **Gastdaten nur an der Teilnahme:** keine gemeinsame Teilnehmerliste und keine Löschfrist je Person.
