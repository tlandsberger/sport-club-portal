# 0015 – Übungsleiterabrechnung

- Status: angenommen
- Datum: 2026-12-22

## Kontext

Übungsleiter rechnen ihre bestätigten Stunden je Monat und Veranstalter ab, die Leiter prüfen und geben frei.
Ausgezahlt wird außerhalb des Portals. Ein vergessener Satz darf nie still mit einem anderen Betrag abgerechnet werden,
und eine eingereichte Abrechnung darf sich durch spätere Änderungen nicht ändern. Die Freigaberegel steht in
[ADR 0006](0006-eigene-freigabe-an-der-rolle.md), die Sperre der Stunden in `events` war dafür vorgesehen
([ADR 0010](0010-funktionen-der-uebungsleiter.md)). Fachlicher Entwurf:
[Etappe 3](../superpowers/specs/2026-12-22-etappe-3-uebungsleiterabrechnung-design.md).

## Entscheidung

**Eigene App `portal.billing`** (Stundensätze, Abrechnungen, Freigabe, PDF, CSV, Benachrichtigungen)

- `billing` meldet sich in `events` und `club` über Registrierungen an (Sperre, Funktionsprüfung, Verwendung von
  Funktionen und Teilnahmen, Auskunft, Bindung von Personen, Demodaten, Vereinswarnung). `events` und `club`
  importieren `billing` nie.

**Stundensätze**

- Satz je **Person, Funktion und „gültig ab“**. Es gilt der jüngste Satz bis zum Termintag. Kein Grundsatz. Nur für
  abrechnungsrelevante Funktionen. Ändern nur durch einen neuen Satz.
- Pflege durch Abteilungsleiter und Vereinsleiter, nie durch Administratoren. Den eigenen Satz und den einer vertretenen
  Person pflegt ein Abteilungsleiter nur mit der Einstellung für eigene Freigaben (Protokollvermerk „eigener Satz“).
  Vereinsleiter pflegen ihren eigenen Satz nur, wenn sie zugleich Abteilungsleiter mit der Einstellung in dieser
  Abteilung sind; bei Vereinsfunktionen nie. Vereinsleiter pflegen auch Sätze deaktivierter Abteilungen (Nachträge).
- **Funktion nur mit Satz:** Eine abrechnungsrelevante Funktion übernimmt nur, wer am Termintag einen Satz hat (neue
  feste Einteilungen: heute; Termine aus Zeitplänen: je Termin). Bestehende Einteilungen bleiben. Beim Einteilen sieht
  die Leitung alle Funktionen, ohne Satz lehnt das Speichern ab.

**Abrechnung**

- **Eine je Person, Monat (Ortszeit) und Veranstalter** (leer = Verein). Ein offener Monat ist kein Datensatz, er wird aus
  den bestätigten Teilnahmen berechnet.
- Beim Einreichen entsteht ein **Schnappschuss** je Einsatz mit Satz und Betrag (auf Cent kaufmännisch gerundet).
- **Sperre:** Eingereicht oder freigegeben sperrt den ganzen Monat der Person beim Veranstalter, auch für neue
  Einteilungen mit abrechnungsrelevanter Funktion. Kein Nachtrag als zweite Abrechnung.
- Zeilen verweisen geschützt (`PROTECT`) auf die Teilnahme. Beim Zurückgeben wird der Verweis gelöst; der Verweis auf
  den Satz ist `SET_NULL`, ein Satz lässt sich löschen, wenn ihn keine eingereichte oder freigegebene Abrechnung nutzt.
- **Frist** (Tag und Folgemonate) und **Freibetrag** sind Vereinseinstellungen; ändern dürfen sie
  Vereinsadministrator und Vereinsleiter. Nach der Frist ist die Abrechnung „verspätet“, Einreichen geht weiter. Der
  Freibetrag wird nur angezeigt.

**Freigabe**

- Nur über `people.rights.can_approve`: Abteilungsleiter des Veranstalters und Vereinsleiter, Administratoren nie;
  eigene Sache nach [ADR 0006](0006-eigene-freigabe-an-der-rolle.md) mit Vermerk „eigene Freigabe“. Darf niemand
  freigeben, warnen die Abrechnung und die Seite „Verein“.
- Die Prüfansicht markiert abgesagte Termine, zu lange Zeiten, doppelte Funktionen und unterschiedliche Dauern am
  selben Termin, sperrt aber nichts.
- **Zurückgeben** mit Pflicht-Rückmeldung, auch nach der Freigabe („Korrigierte Abrechnung“, merkt sich die ersetzte
  Freigabe). Das Änderungsprotokoll vermerkt nur „mit Rückmeldung“, nicht den Text.
- **Zurückziehen:** Hat eine zurückgegebene Abrechnung keine bestätigten Stunden mehr, kann die Person oder ihr
  Vertreter sie löschen (protokolliert).

**Ausgabe und Benachrichtigungen**

- PDF je freigegebener Abrechnung mit `fpdf2` und eingebauter Schrift (Windows-1252; andere Zeichen werden ersetzt),
  Stunden mit zwei Nachkommastellen. CSV je Monat (Semikolon, UTF-8 mit BOM, Formelschutz). Beides entsteht beim Abruf
  und wird protokolliert.
- Benachrichtigungen über `notify`/`notify_person` ohne Beträge und Rückmeldetext: eingereicht an die Freigebenden,
  entschieden an die Person bzw. ihre Vertreter, Erinnerungen am Ersten eines Monats. Bei eigener Freigabe bekommt die
  Person die Entscheidung trotzdem.

## Konsequenzen

- ➕ Spätere Änderungen an Sätzen und Terminen verfälschen keine Abrechnung.
- ➕ `events` bleibt frei von Geld.
- ➖ Ohne Satz lässt sich eine abrechnungsrelevante Funktion nicht übernehmen; die Leitung muss Sätze vorher eintragen.
- ➖ Ein vergessener Einsatz lässt sich nach dem Einreichen nur über Zurückgeben nachtragen.
- ➖ Abrechnungen und Sätze bleiben dauerhaft (`PROTECT` auf die Person); Löschfristen kommen mit Etappe 5.
- ➖ Heruntergeladene PDF- und CSV-Dateien liegen außerhalb der Kontrolle des Portals.

## Verworfene Alternativen

- **Abrechnung in `portal.events`:** `events` trüge Sätze, Freigaben und PDF, die Sperre wäre keine echte Grenze.
- **Nur Export der bestätigten Stunden, Freigabe außerhalb:** verfehlt den Zweck, Freigabe im Portal ohne Papier.
- **Nachtrag als zweite Abrechnung:** Es gäbe nicht mehr genau eine Abrechnung je Person, Monat und Veranstalter.

## Nachtrag (Etappe 5)

Die Fremdschlüssel von Abrechnungen und Stundensätzen auf die Person sind jetzt `CASCADE`: Sie werden mit der Person
gelöscht, nach der Löschsperre aus [ADR 0018](0018-datenschutz-auskunft-und-loeschen.md).
