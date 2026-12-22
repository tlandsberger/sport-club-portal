# 0016 – Erklärungen und Nachweise

- Status: angenommen
- Datum: 2026-12-22

## Kontext

Übungsleiter geben Erklärungen ab und legen Nachweise vor, darunter ein erweitertes Führungszeugnis. Leiter prüfen.
Bisher lief das auf Papier, verstreut und ohne Erinnerung. Das Portal soll erinnern, bevor etwas fehlt oder abläuft,
und nach festen Fristen löschen. Einwilligungen gehören zur selben Etappe und folgen in 4b. Fachlicher Entwurf:
[Etappe 4](../superpowers/specs/2026-12-22-etappe-4-erklaerungen-nachweise-einwilligungen-design.md).

## Entscheidung

**Eine App `portal.compliance`**

- Gemeinsame **Vorlagen** je Veranstalter (Abteilung oder Verein) mit fortlaufend **nummerierten Versionen**. Antworten
  verweisen auf die Version; kein Text wird kopiert. Eine beantwortete Version ist unveränderlich und nicht löschbar.
  Bei Erklärungen entscheidet „Inhalt geändert“, ob neu geantwortet werden muss.
- **Drei Antwortarten** mit eigenen Regeln: Erklärung, Nachweis und Einwilligung. In 4a gibt es Erklärung und Nachweis,
  die Einwilligung ist im Modell vorgesehen und folgt in 4b.
- Die Art steht immer fest, Merkmal und Turnus ab der ersten Antwort.

**Betroffene**

- Übungsleiter ist, wer beim Veranstalter die Rolle hat, in den letzten 12 Monaten eine Funktion an einem nicht
  abgesagten Termin hatte oder in einem laufenden Zeitplan fest eingeteilt ist. Beim Verein zählt jeder Veranstalter,
  deaktivierte Abteilungen zählen nicht.
- Für sich antwortet, wer einen eigenen aktiven Benutzer hat und nicht bekannt minderjährig ist, sonst antworten die
  Vertreter.
- Rollen werden beim Entziehen gelöscht. Deshalb hält ein **Tagesjob** je Person „zuletzt Übungsleiter am“ fest. Das
  ist das Ende der Tätigkeit; fehlt der Tag, gilt das jüngste Antwortdatum.

**Prüfen**

- Für Abteilungsvorlagen derselbe Kreis wie bei Freigaben (`people.rights.can_approve`, [ADR 0006](0006-eigene-freigabe-an-der-rolle.md)):
  nur Leiter, Administratoren nie. Weil die Prüfliste die Rechte gebündelt berechnet, sichert ein Paritätstest ab, dass
  beide Regeln übereinstimmen.
- Vereinsvorlagen prüfen Vereinsleiter und Abteilungsleiter einer Abteilung, in der die Person Übungsleiter ist. Eigene
  Nachweise zu Vereinsvorlagen prüft niemand selbst.
- Vier-Augen-Prinzip je Vorlage: zwei verschiedene Prüfer.

**Führungszeugnis**

- Nur ein Vermerk (eingesehen am, ausgestellt am, kein einschlägiger Eintrag), nie eine Datei. „Nicht bestätigen“
  speichert keinen Grund und löscht die Meldung.

**Hinweise und Erinnerungen**

- **Hinweise statt Sperren** beim Einteilen (für Leiter und Administratoren des Veranstalters) und beim Einreichen (für
  Person und Vertreter).
- Der Erinnerungsvorlauf ist **höchstens 60 Tage**, und „Neue Fassung“ erinnert nur für Versionen, die jünger als 60
  Tage sind: Verschickte Schlüssel werden nach 90 Tagen aufgeräumt, sonst ginge eine einmalige Erinnerung doppelt raus.

**Aufbewahrung**

| Daten | Löschfrist |
|---|---|
| Erklärung zur Übungsleiterpauschale | 10 Jahre nach Ende des Bezugsjahres |
| Andere Erklärungen | 3 Jahre nach Ende der Tätigkeit bzw. nach Ablösung durch eine neuere Abgabe |
| Angenommene Nachweise mit Ablauf | 3 Jahre nach Ablauf |
| Unbefristete und nicht angenommene Nachweise | 3 Jahre nach Ende der Tätigkeit |
| Abgelehnte Nachweise | zusätzlich 3 Jahre nach der Ablehnung, je nachdem, was eher eintritt |
| Führungszeugnis, jeder Stand | 3 Monate nach Ende der Tätigkeit |

**Anbindung**

- `events`, `billing` und `people` werden nur über Registrierungen angebunden (Hinweise, Auskunft, Demodaten, Jobs).
  Keine bestehende App importiert `compliance`; `compliance` darf Services der bestehenden Apps nutzen.

## Konsequenzen

- ➕ Vorlagen, Versionen, Zielgruppen und Erinnerungen gibt es einmal; 4b ergänzt die Einwilligung.
- ➕ Was jemand bestätigt hat, bleibt über die Version nachvollziehbar.
- ➕ Vom Führungszeugnis liegt kein Inhalt im Portal.
- ➖ Fehlende Nachweise verhindern weder Einteilung noch Abrechnung; die Leitung muss auf die Hinweise reagieren.
- ➖ Ein Erinnerungsvorlauf über 60 Tage ist nicht möglich.
- ➖ Beantwortete Versionen und ihre Vorlagen lassen sich nicht löschen; Vorlagen werden deaktiviert.
- ➖ Dateien zu Nachweisen liegen im Volume und in dessen Backups.

## Verworfene Alternativen

- **Eine Tabelle für alle Antworten:** wenige Modelle, aber Prüfung, Widerruf, Anhänge und Löschfristen vermischen sich.
- **Getrennte Bereiche für Übungsleiter-Themen und Einwilligungen:** Vorlagen, Versionen, Zielgruppen und Erinnerungen
  gäbe es doppelt.
- **Text der Vorlage in die Antwort kopieren:** die nummerierte Version leistet dasselbe ohne Kopien.
- **Harte Sperren** beim Einteilen oder Einreichen: Hinweise genügen.
- **Kopie des Führungszeugnisses speichern:** nicht nötig und besonders schützenswert.
