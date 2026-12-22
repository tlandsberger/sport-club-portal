# 0010 – Funktionen statt Rollen am Termin, Zugang Pflicht, Stunden durch die Person

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Übungsleiter übernehmen an Terminen Aufgaben wie Trainer oder Betreuer. „Rolle“ bezeichnet schon die Rollen einer Person
([ADR 0002](0002-personen-und-rollen.md)). Die Abrechnung (Etappe 3) braucht bestätigte Stunden.

## Entscheidung

### Funktionen

- Die Aufgabe am Termin heißt **Funktion** (`EventFunction` je Veranstalter, mit Arten und „abrechnungsrelevant“).
  Jede Funktion ist eine Übungsleiter-Funktion; Teilnehmer haben keine.
- Übernehmen darf nur, wer Übungsleiter des Veranstalters ist (Abteilung: Rolle in dieser Abteilung; Verein: Rolle im
  Verein oder in einer aktiven Abteilung) **und** einen aktiven, eingerichteten Benutzer hat. Eingerichtet heißt:
  Anmeldeweg vorhanden oder schon einmal angemeldet, denn der Mail-Code ist gleichwertig. Das gilt für Eintragen,
  Einteilen, Übertragen, Vertreten und feste Einteilung im Zeitplan.
- **Einteilen** dürfen alle, die den Termin leiten. Sich selbst eintragen und vertreten geht bis zum Ende des Termins.
  Die eigene Funktion lässt sich auch danach noch übertragen.
- Den Abschnitt „Übungsleiter“ sehen Leitung, Übungsleiter des Veranstalters und Eingeteilte.
- **Termin leiten** (ändern, absagen, Ausnahmen): Leitung und Administration, Übungsleiter mit Funktion bis 14 Tage nach
  dem Termin.
- **Fest eingeteilte Übungsleiter** beim Anlegen nur, wenn genau ein Veranstalter wählbar ist, sonst danach am Zeitplan
  oder Termin. Wird die feste Einteilung aufgehoben, gilt das für künftige, nicht gesperrte Termine ohne Nachricht;
  Termine, die dadurch keinen abrechnungsrelevanten Übungsleiter mehr haben, sind als „Übungsleiter fehlt“ markiert;
  zwei Tage vorher erinnert das Portal die Leitung (je Termin einmal).
- **Übungsleiter fehlt:** Wird vor dem Termin der letzte abrechnungsrelevante Übungsleiter ausgetragen, wird der Termin
  markiert und die Leitung benachrichtigt.

### Stunden

- Stunden bestätigen nur die Person selbst und ihre Vertreter, ab Beginn und nur für abrechnungsrelevante Funktionen.
- Bestätigte Stunden blockieren Übertragen, Austragen und „Hat nicht stattgefunden“, bis die Bestätigung zurückgenommen
  ist.
- **Sperre:** `portal.events.locks.register_lock` meldet gesperrte Teilnahmen (für die Abrechnung). Gesperrte Teilnahmen
  lassen keine Änderung an Funktion, Zeit und Stunden zu.

## Konsequenzen

- ➕ Wer eine Funktion hat, kann sie selbst verwalten, vertreten und bestätigen.
- ➕ Stunden stammen von den Personen selbst und sind vor der Abrechnung nachvollziehbar.
- ➖ Helfer ohne Zugang, etwa Kinder, brauchen erst einen Zugang und die Rolle Übungsleiter.
- ➖ Wird ein Benutzer deaktiviert, bleiben Einteilungen stehen; die Leitung sieht sie als „ohne Zugang“.

## Verworfene Alternativen

- **Schalter je Funktion, ob sie eine Übungsleiter-Funktion ist oder bei der Anmeldung gewählt wird:** unnötig, weil
  jede Funktion eine Übungsleiter-Funktion ist und Teilnehmer keine Funktion haben.
- **Funktionen auch ohne Benutzer:** kann später gelockert werden.
- **Leitung bestätigt Stunden:** Das Einreichen in der Abrechnung ist Sache der Person.
