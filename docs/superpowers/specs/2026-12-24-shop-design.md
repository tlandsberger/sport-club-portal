# Shop – Entwurf

- Status: freigegeben
- Datum: 2026-12-24
- Größe: Projekt (eigene App `portal.shop`)

## Ziel und Warum

Abteilungen und der Verein bestellen für ihre Mitglieder Produkte bei Partner-Shops (Vereinskleidung, Ausrüstung).
Heute laufen Bestellungen über Listen, Mails und Messenger; niemand sieht auf einen Blick, wer was in welcher Größe
bestellt, ob bezahlt ist und was schon ausgegeben wurde. Der Shop sammelt Bestellungen im Portal, hält den Stand fest
und sagt Mitgliedern, was sie zahlen müssen.

Das Portal bestellt nicht selbst beim Partner-Shop und nimmt kein Geld an: Es organisiert die Bestellung, die Leitung
bestellt und hakt ab.

## Begriffe

- **Produkt** – etwas, das ein Eigentümer (Abteilung oder Verein) anbietet, mit Preis und Varianten.
- **Variante** – z. B. Größe oder Farbe eines Produkts.
- **Partner-Shop** – bei wem der Eigentümer bestellt; Freitext am Produkt.
- **Sammelbestellung** – Bestellung innerhalb einer **Bestellrunde**.
- **Bestellrunde** – vom Eigentümer angelegt, mit Name, Frist und einer Auswahl seiner Produkte.
- **Einzelbestellung** – Bestellung außerhalb einer Runde, jederzeit, an die Adresse des Mitglieds.
- **Bestellung** – eine pro Person und Runde (bzw. pro Einzelbestellvorgang), mit Positionen.
- **Position** – Produkt, Variante, Anzahl, Freitext (z. B. Namensdruck), Preis.
- **Vorläufiger Betrag / Bestätigter Betrag**, **Zahlungsinformationen**, **bezahlt**, **beim Partner-Shop bestellt**,
  **geliefert**, **verschickt**, **ausgegeben**, **stornieren**.

## Ziele

1. Eigentümer pflegen Produkte: Name, Beschreibung, Bild (optional), Preis, Varianten, Partner-Shop, erlaubte
   Bestellarten („nur Sammelbestellung“ oder „Sammel- und Einzelbestellung“), Versandkosten bei Einzelbestellung
   (Betrag je Produkt; 0 bzw. leer = trägt der Verein), Freitext bei der Bestellung erlaubt ja/nein (mit Bezeichnung,
   z. B. „Namensdruck“), aktiv ja/nein.
2. Eigentümer legen Bestellrunden an: Name, Frist (Datum und Uhrzeit), Auswahl der Produkte. Nach der Frist schließt
   die Runde automatisch; die Leitung kann sie früher schließen oder einmal wieder öffnen.
3. Mitglieder bestellen für sich und vertretene Personen:
   - in einer offenen Runde aus deren Produkten (eine Bestellung je Person und Runde, bis zur Frist änderbar);
   - als Einzelbestellung aus Produkten mit Einzelbestellung, zuzüglich Versandkosten je Produkt.
4. Hinweis bei jeder Bestellung: „Preise und Versandkosten können sich ändern. Den endgültigen Betrag bestätigt die
   Leitung nach der Bestellung.“ Bis zur Bestätigung ist der Betrag vorläufig.
5. Die Leitung bestätigt je Bestellung den Rechnungsbetrag (vorbelegt mit dem vorläufigen) und die
   Zahlungsinformationen (Freitext, vorbelegt mit der Vorlage des Eigentümers, je Bestellung änderbar). Bei Runden:
   „Alle unverändert bestätigen“ und ein Text für alle. Mit der Bestätigung erhält das Mitglied Betrag und
   Zahlungsinformationen (Benachrichtigung, dauerhaft bei der Bestellung).
6. Haken ohne feste Reihenfolge (siehe Regeln): bezahlt, beim Partner-Shop bestellt, geliefert bzw. verschickt,
   ausgegeben (nur Sammelbestellung). Je Runde lassen sich „beim Partner-Shop bestellt“ und „geliefert“ für alle
   Bestellungen eines Partner-Shops auf einmal setzen.
7. Excel-Export einer Runde: Blatt je Partner-Shop mit Produkt, Variante, Anzahl, Freitext, Summe je Variante, sowie
   Blatt „Bestellungen“ (Person, Positionen, Beträge, Haken). Excel-Export der offenen Einzelbestellungen mit
   Lieferadresse.
8. Mitglieder sehen unter „Ich“ ihre Bestellungen und die ihrer Familie mit Stand, Betrag und Zahlungsinformationen.
9. „Zu tun“ und Übersicht melden, was ansteht (siehe unten).
10. Einstellung „Zahlungsinformationen“ (Freitext, Vorlage) für den Verein und je Abteilung, ohne Platzhalter.

## Regeln

### Sichtbarkeit und Bestellen

- Produkte einer Abteilung sehen und bestellen ihre aktiven Mitglieder, Vereinsprodukte alle aktiven
  Vereinsmitglieder; Vertreter für die vertretenen Personen, wenn diese die Bedingung erfüllen.
- Bestellt wird immer für eine Person; jede Bestellung zeigt, wer sie aufgegeben hat.
- Nur-Sammel-Produkte sind nur in einer offenen Runde bestellbar, die sie enthält.
- Inaktive Produkte und Produkte inaktiver Abteilungen sind nicht bestellbar; bestehende Bestellungen bleiben.

### Rechte

- **Shop verwalten** (Produkte, Runden, Bestellungen bearbeiten, bestätigen, abhaken, exportieren): Leiter und
  Administratoren der Abteilung bzw. Vereinsleiter und Vereinsadministratoren für Vereinsprodukte – wie
  `can_manage_events`. *Call des Entwurfs:* Bestätigen eines Rechnungsbetrags ist keine Freigabe im Sinne von ADR 0006,
  daher auch Administratoren.
- Eigene Bestellungen und die Vertretener sieht das Mitglied; fremde Bestellungen sieht nur, wer den Shop des
  Eigentümers verwaltet. Außerhalb der Sicht 404, sichtbar ohne Recht 403.
- Wer den Shop verwaltet, darf auch eigene Bestellungen und die vertretener Personen bestätigen und alle Haken setzen
  (Entscheidung des Maintainers; anders als bei Freigaben nach `can_approve`). Sammelaktionen schließen sie ein.
- Die Leitung legt Bestellungen für jede Person an, die bestellen darf – auch bei geschlossener Runde, solange für
  den betroffenen Partner-Shop noch nicht „beim Partner-Shop bestellt“ gesetzt ist; „aufgegeben von“ ist dann die
  Leitung. Eine solche Bestellung benachrichtigt die Person (bzw. ihre Vertreter).
- Prüfung über `portal/shop/rights.py`, Grundlagen aus `portal/people/rights.py`.

### Haken und Stand

| Haken | Voraussetzung |
|---|---|
| Betrag bestätigt (mit Zahlungsinformationen) | Runde geschlossen bzw. Einzelbestellung aufgegeben; Text nicht leer |
| bezahlt | Betrag bestätigt |
| beim Partner-Shop bestellt | – (vor oder nach Bestätigen/Bezahlen) |
| geliefert (Sammel) / verschickt (Einzel) | beim Partner-Shop bestellt |
| ausgegeben (nur Sammel) | geliefert |

- Haken lassen sich zurücknehmen, solange kein späterer Haken darauf aufbaut.
- Nach der Bestätigung darf die Leitung Betrag und Positionen weiter ändern (z. B. nicht lieferbar); das Mitglied wird
  benachrichtigt und sieht vorher → nachher. Eine Änderung nach „bezahlt“ zeigt die Differenz.
- **Stornieren:** Das Mitglied (bzw. sein Vertreter) storniert selbst, bis der Betrag bestätigt oder beim
  Partner-Shop bestellt ist – was zuerst kommt. Danach nur die Leitung.
- **Abgeschlossen** ist eine Bestellung, wenn sie bezahlt und ausgegeben bzw. verschickt ist, oder storniert.
- Stand für das Mitglied in einem Wort: „vorläufig“, „zu bezahlen“, „bezahlt“, „ausgegeben“/„verschickt“,
  „storniert“; daneben die gesetzten Haken mit Datum.

### Benachrichtigungen (`notify_person`, Push-Benachrichtigung, sonst Mail)

- Betrag bestätigt (mit Betrag und Zahlungsinformationen), Betrag oder Positionen geändert, geliefert (Sammel: „liegt
  zur Ausgabe bereit“), verschickt, von der Leitung storniert.
- Neue Runde: an alle, die bestellen dürfen. Erinnerung einen Tag vor der Frist an die, die noch nicht bestellt
  haben, ist **nicht** Teil dieses Entwurfs.

### „Zu tun“ und Übersicht (Leitung)

- Runde abgelaufen, Beträge noch nicht bestätigt; Einzelbestellungen nicht beim Partner-Shop bestellt; geliefert,
  aber nicht ausgegeben; bestätigt, aber nicht bezahlt (Kennzahl in der Übersicht, kein „Zu tun“ je Bestellung).
- Mitglied: „zu bezahlen“ in „Zu tun“ unter „Ich“.

### Datenschutz

- Änderungen an Bestellungen protokolliert `portal.core.audit.log`.
- Bestellungen gehören in die Auskunft (`portal/privacy/export.py`, über eine Registrierung).
- Abgeschlossene Bestellungen bleiben, solange die Person aktiv ist; sie verschwinden mit der Löschung der Person.
  Offene oder unbezahlte Bestellungen sind ein Grund für die Speicherung und halten die Löschung auf
  (`holds.register_hold`, Grund in `lifecycle.py`), bis sie abgeschlossen oder storniert sind.
- Die Lieferadresse wird beim Aufgeben einer Einzelbestellung aus den Personendaten übernommen (Schnappschuss) und
  ist danach nur für die Leitung sichtbar.

## Calls aus der Prüfung des Entwurfs

- **Haken je Partner-Shop:** „beim Partner-Shop bestellt“, „geliefert“/„verschickt“ und „ausgegeben“ gelten je
  Bestellung und Partner-Shop (eine Bestellung mit Produkten zweier Partner-Shops hat zwei Liefer-Stände). Betrag,
  Zahlungsinformationen und „bezahlt“ gelten je Bestellung. Der Stand in einem Wort nimmt den am wenigsten
  fortgeschrittenen Liefer-Stand; „liegt zur Ausgabe bereit“ geht je Partner-Shop raus.
- **Einzelbestellung:** wie eine Rundenbestellung aufgebaut – ein Vorgang je Person und Eigentümer mit mehreren
  Positionen, auch aus verschiedenen Partner-Shops. Versandkosten fallen einmal je Produkt in der Bestellung an,
  unabhängig von Anzahl und Varianten.
- **Varianten:** eine flache Liste je Produkt (z. B. „S“, „M“, „164“, „Rot, M“); jede Variante darf einen eigenen
  Preis haben (leer = Preis des Produkts). Versandkosten nur am Produkt. Ein Produkt ohne Varianten ist erlaubt.
- **Lieferadresse:** die Adresse der Person, für die bestellt wird, als Schnappschuss beim Aufgeben. Ohne
  vollständige Adresse ist die Einzelbestellung nicht möglich; der Hinweis verlinkt „Meine Daten“. Mitglied und
  Vertreter sehen die Adresse ihrer Bestellung, sonst nur die Leitung.
- **Löschsperre:** Grund für die Speicherung ist jede nicht abgeschlossene, nicht stornierte Bestellung – ohne
  Höchstdauer; die Leitung kann stornieren. Bezahlt, aber nicht ausgegeben, zählt mit.
- **Betrag 0 €:** erlaubt; die Bestellung gilt mit der Bestätigung als bezahlt.

## Nicht-Ziele

- Keine Online-Zahlung, keine Rechnungen nach Steuerrecht, keine Bankdaten der Mitglieder, keine Platzhalter in den
  Zahlungsinformationen, keine Zahlungsfristen.
- Keine Lagerhaltung, keine Bestandsführung, keine Höchstmengen.
- Keine Partner-Shops als eigene Einträge, kein Warenkorb über Eigentümer hinweg, keine Versandpauschale je Shop.
- Kein Zugang für Partner-Shops, keine Schnittstellen.
- Keine Gäste als Besteller.

## Anti-Ziele

- Der Shop darf nicht den Eindruck erwecken, dass der angezeigte Preis verbindlich ist.
- Keine Pflicht-Reihenfolge der Schritte: Vorkasse und Vorleistung des Vereins müssen beide gehen.
- `events`, `billing` und andere Apps importieren `shop` nicht; Anbindung nur über Registrierungen
  (`register_menu`, `todo.register`, `overview`, Auskunft, Löschsperren).

## Ansätze

- **Eigene App, Bestellung je Person und Runde mit Positionen (gewählt):** eine Überweisung, ein Betrag, ein Satz
  Haken je Person und Runde; Einzelbestellungen gleich aufgebaut.
- **Eigene App, jedes Produkt eine Bestellung:** sauberes Storno je Teil, aber mehrere Zahlungen und viel Abhaken.
  Verworfen.
- **Auf Veranstaltungen aufsetzen** (Runde als Termin mit Anmeldung und Zusatzfragen): keine Beträge, kein „bezahlt“,
  verbiegt beide Bereiche. Verworfen.

## Entschieden vom Maintainer

- Sammel- und Einzelbestellungen; je Produkt ggf. nur Sammelbestellung.
- Versandkosten je Produkt, nur bei Einzelbestellung, ggf. vom Mitglied zu tragen.
- Hinweis, dass Preise und Versandkosten abweichen können; Leitung bestätigt bzw. ändert den Rechnungsbetrag, erst
  danach erhält das Mitglied die Zahlungsinformationen.
- Bezahlung nur als Haken offen/bezahlt.
- Reihenfolge von Bestellen beim Partner-Shop und Bezahlen ist frei.
- Zahlungsinformationen als Freitext je Bestellung, Vorlage aus der Einstellung von Abteilung bzw. Verein, ohne
  Platzhalter, ohne Fristen.
- Bestellrunden mit Frist und einer Auswahl von Produkten (Variante A).
- Eine Bestellung pro Person und Runde.
- Wer den Shop verwaltet, darf auch eigene Bestellungen bestätigen und alle Haken setzen.
- Die Leitung darf Bestellungen für andere anlegen, auch nach der Frist, solange noch nicht beim Partner-Shop bestellt
  ist.
- Abgeschlossene Bestellungen nicht löschen, solange das Mitglied aktiv ist.

## Oberfläche (Vorschlag)

- Bereich „Ich“: Menüpunkt „Shop“ (Produkte und offene Runden der eigenen Abteilungen und des Vereins) und
  „Meine Bestellungen“ (mit Familie).
- Bereich Abteilung bzw. „Verein“: „Shop“ mit Reitern „Produkte“, „Bestellrunden“, „Einzelbestellungen“.
- Seite einer Runde: Kopf mit Frist und Stand, Tabelle je Partner-Shop, Bestellungen mit Haken; Hauptaktion je nach
  Stand („Runde schließen“, „Beträge bestätigen“).
- Einstellung „Zahlungsinformationen“ bei den Einstellungen der Abteilung bzw. des Vereins.

## Rahmen

- Django-App `portal.shop` mit `models.py`, `services.py`, `rights.py`, `menu.py`, Admin über `PortalAdmin`.
- Beträge als `Decimal` in Euro mit zwei Nachkommastellen.
- Bilder wie Anhänge: Endung und Größe prüfen, Auslieferung über eine View (keine `MEDIA_URL`).
- Vereinsneutral; Demodaten mit fiktiven Produkten und Partner-Shops.
- Hilfe: neues Kapitel „Shop“; Screenshots; E2E mit axe für alle neuen Seiten.
- ADR für den Shop (Begriffe, Rechte, Haken, Datenschutz).

## Dem Umsetzenden überlassen

Datenmodell im Einzelnen, Bestellnummern-Format, Aufteilung der Views, Wortlaut der Benachrichtigungen, Layout der
Exporte, Reihenfolge der Aufgaben.
