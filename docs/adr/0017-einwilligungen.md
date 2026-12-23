# 0017 – Einwilligungen

- Status: angenommen
- Datum: 2026-12-23

## Kontext

Personen bzw. ihre Vertreter erteilen oder widerrufen Einwilligungen, zum Beispiel zu Fotos oder zur Weitergabe von
Daten. Anders als Erklärungen und Nachweise betreffen sie nicht nur Übungsleiter, sondern auch Mitglieder und Gäste
ohne Benutzer. Leiter müssen den Stand sehen und Zettel nachtragen können.
[ADR 0016](0016-erklaerungen-und-nachweise.md) hat die Einwilligung als dritte Antwortart vorgesehen. Fachlicher
Entwurf: [Etappe 4](../superpowers/specs/2026-12-22-etappe-4-erklaerungen-nachweise-einwilligungen-design.md).

## Entscheidung

**Vorlagen und Einträge**

- Einwilligungen liegen in `portal.compliance` und nutzen dieselben Vorlagen und nummerierten Versionen. Sie sind nicht
  auf einen Zweck beschränkt; der Zweck steht im Text.
- Zielgruppe je Vorlage (Mehrfachauswahl): Übungsleiter, Vereinsmitglieder (nur Vereinsvorlagen),
  Abteilungsmitglieder, Gäste.
- Jeder Vorgang ist ein **Eintrag** (`ConsentRecord`): Person, Version, Ja oder Nein, Zeitpunkt, wer (Name als
  Schnappschuss), Weg (Portal, Gast-Seite, auf Papier). Kein Text wird kopiert. Antwort, Version und Zeitpunkt ändern
  sich nie.
- **Stand** ist der jüngste Eintrag auf der jüngsten Version mit „Inhalt geändert“ oder einer späteren. Sonst ist die
  Einwilligung offen, also nicht erteilt.
- Ob ein Nein ein Widerruf oder eine Ablehnung ist, steht als **Kennzeichen am Eintrag**. Es wird beim Anlegen gesetzt
  und bei nachgetragenem Papier neu berechnet. So bleibt die Anzeige richtig, wenn der Löschjob ältere Einträge
  entfernt.

**Wer antwortet**

- Wie bei Erklärungen: wer einen eigenen aktiven Benutzer hat und nicht bekannt minderjährig ist, selbst, sonst die
  Vertreter. Einwilligungen der Vertreter gelten nach dem 18. Geburtstag weiter; die Person bekommt dann den Hinweis,
  sie zu prüfen.
- **Widerruf ist immer möglich**, auch bei inaktiver Vorlage, deaktivierter Abteilung oder wenn die Person nicht mehr
  zur Zielgruppe gehört. Neu einwilligen geht nur, solange die Vorlage die Person betrifft. Solche geltenden
  Einwilligungen stehen unter „Meine Daten“, auf der Gast-Seite (Vorlagen für Gäste) und in der Übersicht unter „Nicht
  mehr abgefragt“.

**Papier**

- Nur Leiter und Administratoren des Veranstalters, bei Vereinsvorlagen Vereinsleiter und Vereinsadministratoren, dazu
  Leiter und Administratoren einer Abteilung für deren Personen. Eine Sperre für eigene oder vertretene Personen gibt es
  nicht, weil nichts freigegeben wird.
- Zeitpunkt ist der Tag der Unterschrift um 12:00 Uhr, bei heute der Moment der Erfassung.
- Ein **Duplikat ist derselbe Zettel** (Person, Version, Ja oder Nein, Papier, Datum), nicht derselbe Stand.

**Gäste**

- Gäste antworten auf ihrer Gast-Seite, angebunden über `events.guests.register_guest_page_section`. Sie sehen nur
  Vorlagen mit der Zielgruppe Gäste.
- Volljährige Gäste antworten per Klick. Minderjährige und Gäste ohne Geburtsdatum nur mit dem Namen der
  erziehungsberechtigten Person, der am Eintrag steht.

**Anzeige und Erinnerungen**

- Unter „Meine Daten“ über `people.services.register_my_data_section`; `people` importiert `compliance` nicht.
- Am Termin und in der Teilnehmerliste sind Einwilligungen **nicht sichtbar**.
- Nach „Inhalt geändert“ wird einmal erinnert, wer vorher geantwortet hatte (Ja oder Nein). Wer nie geantwortet hat und
  Gäste bekommen keine Erinnerung.

**Aufbewahrung**

- Abgelöste und widerrufene Einträge werden 3 Jahre nach Widerruf bzw. Ablösung gelöscht. Der jüngste Eintrag und der
  geltende Stand bleiben, solange die Person existiert.
- Einwilligungen binden Gäste nicht: Der Gast-Löschjob löscht sie mit.

## Konsequenzen

- ➕ Verlauf und Stand sind nachvollziehbar, ohne Texte zu kopieren.
- ➕ Widerrufen ist so einfach wie Einwilligen.
- ➕ Gäste willigen ohne Benutzer ein.
- ➖ Falsche Einträge lassen sich nicht löschen, nur durch einen neuen Eintrag korrigieren.
- ➖ Bei Gästen wird der Name der erziehungsberechtigten Person nicht geprüft.
- ➖ Übungsleiter sehen den Stand nicht am Termin.
- ➖ Nachgetragene Zettel mit Nein, Ja, Nein am selben Tag erfassen das zweite Nein nicht (praxisfern).

## Verworfene Alternativen

- **Widerruf nur, solange die Vorlage die Person fragt:** Widerrufen wäre schwerer als Einwilligen.
- **Duplikate am Stand erkennen:** Eine jüngere Unterschrift ginge verloren, wenn ein älterer Zettel erst danach
  nachgetragen wird.
- **Einwilligungen am Termin anzeigen:** eigene Entscheidung zu einem späteren Zeitpunkt.
