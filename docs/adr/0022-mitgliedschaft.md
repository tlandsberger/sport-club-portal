# 0022 – Mitgliedsanträge, Austritt, Tarife und SEPA-Mandate

- Status: angenommen
- Datum: 2026-12-24

## Kontext

Mitgliedsanträge kommen auf Papier oder per Mail, Kündigungen formlos. Die Vereinsleitung trägt alles von Hand ein,
rechnet Austrittsdaten nach und sammelt Bankdaten für den Beitragseinzug getrennt. Anträge sollen auch Menschen ohne
Zugang stellen können. Den Einzug macht der Verein weiter außerhalb des Portals. Fachlicher Entwurf:
[Mitgliedschaft](../superpowers/specs/2026-12-24-mitgliedschaft-design.md).

## Entscheidung

**App und Begriffe**

- Eine eigene App `portal.membership`. Nur `privacy` importiert sie. Menü, „Zu tun“, Abschnitte der Personenseite und
  von „Meine Daten“ und die Jobs hängen über Registrierungen; dafür bekommt `people` den Hook `register_person_section`.
- Begriffe: „Mitgliedsantrag“, „Mitglied werden“, „Annehmen“, „Ablehnen“, „Austritt erklären“, „Kündigungsregeln“,
  „Tarif“, „Vereinstarif“, „Abteilungstarif“, „SEPA-Mandat“, „Mandatsreferenz“, „Gläubiger-ID“, „Kontoinhaber“,
  „Tarif prüfen“, „Mitgliedsanträge annehmen“, „Alter für Tarife“ („Jahrgang“, „Geburtsdatum“).

**Rechte**

- Anträge und Austritte sehen Vereinsleiter und Vereinsadministratoren. Entscheiden, Austritte ändern, zurücknehmen und
  eintragen, Tarife, Kündigungsregeln, SEPA, Einstellungen, volle IBAN und Export: nur Vereinsleiter. Auch Eintritte in
  Abteilungen entscheidet die Vereinsleitung. Keine neue Rolle für die Kasse.
- Abteilungsleitung und -administration sehen nur den Tarif der Abteilungsmitgliedschaft, keine Bankdaten.
- **Eigene Sachen** entscheidet ein anderer Vereinsleiter ([ADR 0006](0006-eigene-freigabe-an-der-rolle.md)): selbst
  gestellt, für die eigene oder eine vertretene Person, Zusammenführen mit einer solchen, mit eigener E-Mail-Adresse
  oder mit möglicher Doppelung zu einer solchen Person.
- **Minderjährig** ist nur, wessen Geburtsdatum bekannt ist und unter 18 liegt. Dann handeln nur die Vertreter (Antrag
  unter „Ich“, Austritt, Bankverbindung); die Minderjährigen sehen nur. Ohne Geburtsdatum handelt die Person selbst.

**Anträge**

- Öffentliches Formular nur, wenn „Mitgliedsanträge annehmen“ an ist und nichts fehlt: Gläubiger-ID, ein aktiver
  Vereinstarif, Adresse der Datenschutzerklärung, die Kündigungsregel des Vereins und ein eingerichteter Mail-Versand
  mit lesbarem Passwort (ohne ihn kämen Bestätigungslink und Ergebnis nicht an; im Entwicklungsmodus genügt die
  Konsole). Fehlt etwas, gilt „geschlossen“, auch für den Menüpunkt „Mitgliedschaft“ unter „Ich“.
  Eine Bestätigung bleibt möglich, auch wenn das Formular inzwischen aus ist.
- Bestätigung per Mail (Link 7 Tage, erst das POST bestätigt), höchstens 5 Anträge je IP-Hash und Stunde (IPv6 je
  /64-Netz), höchstens 3 unbestätigte Anträge an dieselbe Zieladresse innerhalb von 24 Stunden (weitere
  entstehen nicht und lösen keine Mail aus, die Antwort bleibt gleich), Honeypot, keine Auskunft, ob eine Person schon existiert. Begrenzung und Anlegen laufen
  in einer Transaktion (SQLite ``IMMEDIATE``).
- **Einladung nach dem Zusammenführen** nur an die vorher gespeicherte Adresse der vorhandenen Person bzw. Vertretung
  und nur, wenn der Antrag dieselbe Adresse nennt; eine Adresse allein aus dem Antrag lädt nie eine vorhandene
  Person ein, die E-Mail-Adresse wird nur nach ausdrücklicher Wahl übernommen. Fehlt der Antragsteller eines Antrags
  unter „Ich“ (gelöscht), entstehen weder Vertretung noch Einladung aus dem Antrag.
- Je Mitgliedschaft Annehmen oder Ablehnen. Vor dem Annehmen zeigt das Portal mögliche Doppelungen; die
  Vereinsleitung legt neu an oder führt zusammen. Wer schon Vereinsmitglied ist, bekommt keinen zweiten Eintritt. Ein
  **Wiedereintritt** ist erst nach wirksamem Austritt möglich; bis dahin bleibt die Mitgliedschaft mit erklärtem
  Austritt bestehen.
- Unter „Ich“ entfällt der Mandatsschritt, wenn die Person ein laufendes Mandat hat.

**Austritt**

- Wirkt **sofort und ohne Freigabe** zum Datum nach den Kündigungsregeln: frühestes Ende des Termins (Monat, Quartal,
  Halbjahr, Jahr) am oder nach Eingang plus Frist (0 bis 24 Monate). Abteilungsregel vor Vereinsregel; eine Abteilung
  endet nie nach dem Verein. Die Vereinsleitung nimmt zur Kenntnis, ändert, nimmt zurück (bis zum Austrittsdatum)
  oder trägt ein. Je Mitgliedschaft wirkt nur ein Austritt. Ändern und Zurücknehmen nur beim geltenden Austritt
  (Datum steht noch an der Mitgliedschaft, kein jüngerer Vereinsaustritt); ältere bleiben zur Ansicht.

**Tarife**

- Höchstens ein Tarif je Mitgliedschaft. **Alter für Tarife** ist einstellbar: „Jahrgang“ (laufendes Jahr minus
  Geburtsjahr, Vorgabe) oder „Geburtsdatum“. Ohne Geburtsdatum passen nur Tarife ohne Altersgrenze. „Tarif prüfen“
  ist ein Hinweis, das Portal ändert Tarife nie selbst.
- Zuordnungen verweisen auf den Tarif, sie sind keine Schnappschüsse. Das Portal berechnet keine Beiträge.

**SEPA-Mandate und Verschlüsselung**

- Kontoinhaber und IBAN sind mit dem **Geheimschlüssel des Portals** verschlüsselt (`portal.core.crypto`, wie das
  SMTP-Passwort, [ADR 0019](0019-schluessel-automatisch.md)). Kein eigener Schlüssel. Nach einem Schlüsselwechsel zeigt
  das Portal „Bankdaten nicht lesbar (Geheimschlüssel geändert)“ statt eines Fehlers.
- Angezeigt wird `•••• 1234`. Die volle IBAN gibt es nur für Vereinsleiter („IBAN anzeigen“, Export) und in der
  Auskunft für alle, die für die Person handeln; Abrufe stehen im Änderungsprotokoll. Nie in Mails,
  Benachrichtigungen, Protokolltexten oder technischer Verwaltung.
- Mandatsreferenz `M-<JJJJ>-<NNNNN>`, je Jahr fortlaufend, nie neu vergeben. Der erteilte Mandatstext wird als
  Schnappschuss gespeichert; Mandate von Papier haben keinen.
- Ein Mandat gilt für alle Mitgliedschaften; ein neues beendet das laufende. Es endet mit dem Austritt aus dem Verein
  und lebt beim Zurücknehmen wieder auf. Endet die Mitgliedschaft auf anderem Weg (Personenseite), beendet ein
  täglicher Job das Mandat nach dem Austrittsdatum.
- Mandate und Bankverbindungen nur für Vereinsmitglieder, auch von Papier.

**Datenschutz und Fristen**

- Unbestätigte Anträge werden nach **7 Tagen** gelöscht, abgelehnte **3 Monate** nach der Entscheidung. Angenommene
  werden auf die Entscheidung reduziert; die Daten stehen dann bei der Person. Der IP-Hash wird nach einem Tag geleert.
- Anträge, Austritte, Tarife und Mandate stehen in der Auskunft und werden mit der Person gelöscht. Protokolltexte zu
  Anträgen ohne Person nennen nur die Nummer.
- SEPA-Mandate sind eine **Löschsperre** ([ADR 0018](0018-datenschutz-auskunft-und-loeschen.md)): laufend ohne Ende,
  beendet bis **14 Monate** nach dem Ende.

## Konsequenzen

- ➕ Antrag, Entscheidung, Austritt, Tarif und Mandat an einem Ort, mit Protokoll.
- ➕ Austrittsdaten rechnet das Portal nach einstellbaren Regeln.
- ➖ Ohne den Geheimschlüssel sind alle Bankdaten verloren. Er muss mit der Sicherung aufbewahrt werden
  (`docs/betrieb.md`).
- ➖ Gibt es nur einen Vereinsleiter, bleiben dessen eigene Anträge liegen.
- ➖ Der Austritt wirkt ohne Prüfung; Fehler korrigiert die Vereinsleitung nachträglich.
- ➖ Ein Wiedereintritt überschreibt das Eintrittsdatum an der Mitgliedschaft
  ([ADR 0002](0002-personen-und-rollen.md)). Austritte behalten das frühere Datum, das Änderungsprotokoll die alten.
- ➖ Wird ein Austrittsdatum außerhalb der Mitgliedschaft erst früher und dann später gesetzt, bleibt ein vom täglichen
  Job beendetes Mandat beendet.
- ➖ Ein öffentliches Formular ist angreifbar; Begrenzung und Bestätigung mindern Missbrauch, verhindern ihn nicht ganz.

## Verworfene Alternativen

- **Ausbau von `portal.people`:** weniger Struktur, aber die große App bekäme Bankdaten und Antragslogik dazu.
- **Austritt mit Freigabe:** Die Kündigung ist einseitig und braucht keine Zustimmung.
- **Eigener Schlüssel für Bankdaten:** ein zweites Geheimnis, das gesichert werden muss.
- **Beitragsberechnung, Lastschriftdatei, Online-Signatur:** nicht Teil dieses Schritts.

## Nachtrag 2026-12-25

- **Änderungen außerhalb der Mitgliedschaft:** `people` hat den Hook `register_membership_change`. Er läuft in der
  Transaktion der Änderung. `membership` ignoriert darüber, was sie selbst ausgelöst hat. Sonst gilt:
  - Ein gesetztes oder zurückgenommenes Ende einer Abteilung merkt sich ein laufender Vereinsaustritt. Beim
    Zurücknehmen stellt er diesen Stand her.
  - Wird ein Vereinsaustritt zurückgenommen oder auf später verlegt, läuft ein vom täglichen Job zu diesem Datum
    beendetes Mandat wieder, wenn es kein neueres gibt.
- **Technische Verwaltung:** Ein geändertes Austrittsdatum einer Vereins- oder Abteilungsmitgliedschaft läuft über
  `people.services`, mit deren Prüfungen, Folgen und Hooks. Anlegen, Löschen und die übrigen Felder speichert sie weiter
  direkt.
- **Gast:** Die Rolle Gast endet erst, wenn die Vereinsmitgliedschaft beginnt. Liegt der Eintritt bei der Annahme in der
  Zukunft, beendet sie ein täglicher Job ab dem Eintritt.
- **Austritt:** `Resignation.joined_on` hält das Eintrittsdatum zur Zeit der Erklärung fest (leer: unbekannt).
- **Zwischenstand des Antragsformulars:** Er kann Bankdaten enthalten. Ein Job entfernt alle 5 Minuten Stände, die
  älter als 2 Stunden sind, aus den Datenbank-Sitzungen. Die Sitzung selbst bleibt.
- **Löschen einer Person:** Es beendet alle Datenbank-Sitzungen des Benutzers, auch solche ohne allauth-`UserSession`.
