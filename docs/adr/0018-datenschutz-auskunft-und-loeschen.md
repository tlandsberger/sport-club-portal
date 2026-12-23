# 0018 – Datenschutz: Auskunft und Löschen

- Status: angenommen
- Datum: 2026-12-23

## Kontext

Vor dem produktiven Einsatz müssen Personen Auskunft über ihre Daten bekommen, und das Portal muss Personen und
Benutzer löschen, sobald nichts sie mehr trägt. Vertretungen sollen mit der Volljährigkeit enden.
[ADR 0015](0015-uebungsleiterabrechnung.md) hat Abrechnungen und Sätze bis hierhin geschützt aufbewahrt. Das Portal ist
keine Buchhaltung; die Belege bewahrt die Kasse auf. Fachlicher Entwurf:
[Etappe 5](../superpowers/specs/2026-12-23-etappe-5-datenschutz-design.md).

## Entscheidung

**App**

- Eine neue App `portal.privacy` für Auskunft, Löschen und Fristen. Sie darf alle bestehenden Apps importieren; keine
  bestehende App importiert `privacy`. Anzeige, Menüeinträge und Filter an Liste und Personenseite hängen über
  Registrierungen in `people`.

**Grund für die Speicherung**

- Tragend sind: Vereinsmitgliedschaft ohne Austritt oder mit Austritt ab heute, ein laufender Abteilungszeitraum, eine
  Rolle (auch Gast), die Vertretung einer getragenen, nicht volljährigen Person, eine feste Einteilung in einem laufenden
  Zeitplan.
- Nicht tragend sind: Benutzer, Erklärungen, Nachweise, Einwilligungen, Abrechnungen, Stundensätze, Teilnahmen,
  Favoriten, Abos.

**Vormerkung und Frist**

- Ein Tagesjob merkt nicht getragene Personen vor: Löschdatum = Tag des Wegfalls + 3 Monate, bei Austritt ab dem
  Austrittsdatum.
- Gründe ohne eigenes Enddatum (Rolle, Vertretung, laufender Zeitplan) hält jeder Lauf je Person als **Merker** fest.
  So gilt nach entzogener Rolle die volle Frist, ein rückwirkend eingetragener Austritt zählt aber mit seinem Datum.
- **Mindestfrist:** frühestens ein Monat nach der Nachricht.
- Trägt wieder etwas, verschwindet die Vormerkung.

**Nachricht**

- Direkt per Mail, einmal je Vormerkung, an den Benutzer der Person, sonst die aktiven Benutzer der Vertreter, sonst die
  E-Mail-Adresse der Person.
- Die Nachricht **muss zugestellt sein**: Erst wenn das Mail-Backend sie angenommen hat, gilt sie als verschickt. Bis
  dahin wird nicht gelöscht, der nächste Lauf versucht es erneut und schiebt das Löschdatum auf frühestens den
  Versandtag + 1 Monat. Ein Empfänger genügt. Ohne Empfänger wird ohne Nachricht gelöscht.

**Löschen**

- Nur über `privacy.deletion.delete_person`, mit allem, was an der Person hängt. Fremdschlüssel von Abrechnungen und
  Sätzen auf die Person sind dafür `CASCADE`.
- **Löschsperre:** Eine eingereichte Abrechnung sperrt ohne Ende, eine freigegebene bis zum Ende des Folgemonats der
  Freigabe. Sie gilt automatisch und auf Wunsch.
- **Abrechnungen werden mit der Person gelöscht.** Die Kasse bewahrt PDF und CSV selbst auf.
- **Auf Wunsch** löschen nur Vereinsleiter und Vereinsadministratoren, auch aktive Personen, mit Bestätigungsseite. Nie
  die eigene Person und nie den letzten Vereinsadministrator.
- Die **technische Verwaltung löscht keine Personen**: Nur der Service prüft Rechte und Sperren, besetzt Plätze nach,
  protokolliert und benachrichtigt.
- Im Protokoll bleibt ein Eintrag „Person gelöscht (Grund)“ mit der internen Nummer, ohne Namen.
- **Bewusste Ausnahme:** Namen in Datensätzen anderer Personen bleiben (wer freigegeben, geprüft oder erfasst hat,
  erziehungsberechtigte Person an einer Einwilligung). Sie belegen die Daten der anderen Person. Ebenso Protokolltexte
  unter deren Nummer, bis sie nach einem Jahr ablaufen.
- Die Regel für Gäste (90 Tage) bleibt, wie sie ist.

**Auskunft**

- Alle Daten einer Person in festen Abschnitten als Seite, PDF und JSON, ohne Geheimnisse und ohne Dateiinhalte.
  Dazu gehören auch Sitzungen, versandte Benachrichtigungen und Einladungen.
- Für die eigene Person, für vertretene nicht volljährige Personen und, für jede Person, für Vereinsleiter und
  Vereinsadministratoren. Abteilungen nicht: Sie sähen sonst Daten fremder Abteilungen. Jeder Abruf wird protokolliert.

**Volljährigkeit**

- Vorankündigung an die Vertreter einen Monat vor dem 18. Geburtstag, zwischen 9 und 20 Uhr. Am 18. Geburtstag löst
  der Tagesjob die Vertretungen. Er läuft vor dem Vormerken, das Vormerken vor dem Löschen.

## Konsequenzen

- ➕ Löschen und Fristen laufen ohne Zutun.
- ➕ Niemand wird gelöscht, ohne vorher Bescheid zu bekommen, wenn es eine Adresse gibt.
- ➖ Ist der Mail-Versand nicht eingerichtet, warten Löschungen.
- ➖ Die Kasse muss Belege selbst aufbewahren.
- ➖ Beim ersten Lauf mit Bestandsdaten werden alle ohne Grund auf einmal vorgemerkt und angeschrieben.
- ➖ Gelöschte stehen in Backups, bis diese ablaufen; eine Wiederherstellung bringt sie zurück.

## Verworfene Alternativen

- **Abrechnungen 8 bis 10 Jahre aufbewahren und die Person auf Name und Abrechnungsdaten kürzen:** jahrelang Restdaten,
  eigene Frist und ein zweiter Personenzustand.
- **Abrechnungen von der Person lösen (Name als Schnappschuss):** personenbezogen bleiben sie trotzdem, also nur
  scheinbar gelöscht.
