# 0020 – Bereiche als Navigation

- Status: angenommen
- Datum: 2026-12-23

## Kontext

Das Menü kannte nur „persönlich“ und „Verwaltung“. Für welchen Veranstalter jemand handelt, wählte erst die einzelne
Seite über einen Wechsler. Wer mehrere Ämter hat, sah nicht, in welcher Funktion er handelt. Personen ohne Amt sahen
eine Oberfläche, die für Funktionäre gebaut ist. Fachlicher Entwurf:
[Bereiche](../superpowers/specs/2026-12-23-bereiche-ux-design.md). Die Rechte aus [0004](0004-rechte-mit-abteilungsbezug.md)
und [0006](0006-eigene-freigabe-an-der-rolle.md) bleiben.

## Entscheidung

**Orte entlang der Datenstruktur**

- Fast alles gehört zu genau einer Wurzel: Person bzw. Familie, Abteilung oder Verein. Jede Wurzel, in der jemand
  etwas zu tun hat, ist ein Bereich: „Ich“, je Abteilung einer, „Verein“.
- **Kein Sammelbegriff in der Oberfläche.** Der Umschalter zeigt nur Namen mit Symbol. Hilfe und Doku sagen
  „Bereiche“.
- **Eigene und vertretene Personen sind ein Bereich** (Familie), nicht je Person einer. Familienansicht und
  „Zu tun“ stehen im [Nachtrag](#nachtrag-familie-zu-tun-und-übersichten).
- **Eine Abteilung ist nur bei eigenem Amt ein Bereich** (Abteilungsleiter oder Abteilungsadministrator dort, aktive
  Abteilung), auch für Vereinsleiter und Vereinsadministratoren. Alle übrigen Abteilungen bearbeiten sie im Verein mit
  dem Filter „Abteilung“.
- Wer nur „Ich“ hat, sieht keinen Umschalter.

**Bereich in der Adresse**

- Der Bereich steht im vorhandenen Veranstalter-Segment (`verein` oder die ID der Abteilung). Seiten von „Ich“ haben
  keines. Es gibt keinen gemerkten Bereich: Jeder Link trägt seinen Bereich selbst. Alte Adressen ohne Segment leiten
  weiter.
- Ruft die Vereinsleitung ohne Amt eine Adresse der Abteilung auf, leitet das Portal auf dieselbe Seite im Verein mit
  Filter `abteilung` (nur GET). Ohne Recht bleibt es bei 404 bzw. 403.
- Seiten zu einem einzelnen Eintrag (Person, Termin, Vorlage, Abrechnung …) haben kein Segment. Die View ordnet sie dem
  Veranstalter des Eintrags zu. `?bereich=` nennt die Herkunft eines Links und gilt nur für Bereiche, die der Benutzer
  hat. Ein Parameter vergibt nie ein Recht.

**Menü je Bereich**

- Jede Fach-App steuert ihre Punkte in `AppConfig.ready` über `core.areas.register_menu` bei. `core` kennt die Apps
  nicht.
- Die Punkte prüfen ihre Rechte über die einmal je Anfrage geladenen Ämter (`people.rights.offices`), nicht über die
  Rechte-Funktionen der Apps. Das hält die Zahl der Abfragen klein.
- **Pflicht:** Wer die Rechte einer App ändert, ändert das Menü mit. Der Test
  `test_menu_matches_app_rights` (`portal/core/tests/test_areas.py`) sichert, dass beide gleich sind; er ist bei
  jeder solchen Änderung anzupassen.

## Folgen

- Jede Seite außerhalb von „Ich“ zeigt ihren Bereich über dem Titel. Die Veranstalter-Wechsler entfallen; im Verein
  gibt es stattdessen den Filter „Abteilung“.
- Vereinsaktionen (Mitgliedschaften, Rumpfdaten, Import, Person löschen, Auskunft) gibt es nur im Bereich „Verein“.
- Wer Vereins- und Abteilungsleiter ist, erreicht dieselben Seiten über beide Bereiche.
- Jede neue Verwaltungsseite braucht ein Veranstalter-Segment (oder `assign_area`) und einen Menüpunkt über
  `register_menu`.
- Eltern ohne Amt haben den Menüpunkt „Personen“ nicht mehr, nur „Daten“. Abteilungsadministratoren finden ihre
  Einstellungen unter „Einstellungen“ statt „Abteilungen“.
- Die Regel für Menürechte steht an zwei Stellen (Menü und App-Rechte); der Paritätstest ist die Absicherung.

## Verworfen

- **Aufgaben zuerst, flache Navigation mit Etiketten** (Ansatz B): Listen blieben gemischt. Die Aufgabenliste
  übernehmen wir für die Startseite.
- **Rollen-Modus wie ein Profilwechsel** (Ansatz C): Rollen überschneiden sich, man schaltet ständig um, und
  persönliche Dinge passen in keine Rolle.
- **Vereinsleitung mit jeder Abteilung als Bereich** (Variante a): lange Liste.
- **Vereinsleitung nur mit „Verein“ und Filter** (Variante b): Wer zugleich Abteilungsleiter ist, verlöre seinen Ort.

## Nachtrag: Familie, „Zu tun“ und Übersichten

### Entscheidung

**Familie in „Ich“**

- Die Personen kommen aus `events.visibility.own_persons` (eigene und vertretene). Rechte und Volljährigkeit bleiben.
- `?person=` wirkt nur für Personen der Familie. Auf „Termine“ zeigt jeder andere Wert „Alle“. „Meine Daten“ hat
  Reiter je Person unter derselben Adresse `/meine-daten/?person=`; eine fremde Person ergibt dort 404.

**„Zu tun“ und Kennzahlen**

- Aufgaben meldet jede Fach-App in `ready()` über `portal/core/todo.py` (`Todo`, `register`, `collect`), Kennzahlen
  über `portal/core/overview.py` (`Figure`, `register_figures`). `core` kennt keine Fach-App.
- Eine Kennzahl-Quelle ist `FigureSource = Callable[[Area, Viewer, DepartmentFilter | None], Iterable[Figure]]`; der
  dritte Parameter ist der Filter „Abteilung“ der Vereinsübersicht (sonst `None`). `Todo` trägt dafür im Feld
  `organizer: str | None` das Segment des Veranstalters (`verein` oder die ID der Abteilung; `None` in „Ich“).
- Jede Quelle prüft die Rechte ihrer App, fasst je Art und Bereich bzw. Person zusammen und kommt mit einer festen Zahl
  Abfragen aus. Links in den richtigen Bereich baut `areas.area_link`.
- Die Startseite zeigt alle Aufgaben, die Übersicht `uebersicht/<scope>/` die des Bereichs, dazu Kennzahlen und
  Schnellzugriffe auf seine Menüpunkte.

**Festlegungen aus der Umsetzung**

- **R12:** Einzelpersonen lesen „Du bist angemeldet.“, „Du stehst auf der Warteliste.“ und „Du bist abgemeldet.“ statt
  ihres Namens.
- **R13:** Die Leiste „Alle · <Vorname> …“ gibt es erst ab zwei Personen.
- **R14:** Die eigene Person steht in der Leiste, wenn sie Mitglied, Übungsleiter oder angemeldet ist. Die gewählte
  Person grenzt auch die Auswahl von Veranstalter und Veranstaltung ein.
- **R15:** Jede offene Einwilligung ist eine Aufgabe, auch eine nie beantwortete ältere.
- **R16:** Alle Benutzer haben die Karte „Zu tun“, auch wer nur „Ich“ hat.
- **R17:** „Übersicht“ ist der erste Menüpunkt in Abteilung und Verein; der Umschalter führt dorthin.

### Folgen

- Eine neue Aufgabenart oder Kennzahl braucht nur eine Quelle in ihrer App und die Anmeldung in `ready()`.
- Bei vielen Bestandsdaten kann R15 viele Aufgaben erzeugen. Ein Zeitfenster lässt sich nachrüsten.
