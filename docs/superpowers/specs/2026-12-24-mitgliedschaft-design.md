# Mitgliedsanträge, Austritte, Tarife und SEPA-Mandate – Entwurf

- Status: freigegeben
- Datum: 2026-12-24
- Größe: Projekt (eigene App `portal.membership`)

## Ziel und Warum

Mitgliedsanträge kommen heute auf Papier oder per Mail, Kündigungen formlos; die Vereinsleitung trägt alles von Hand
ein, rechnet Austrittsdaten nach und sammelt Bankdaten für den Beitragseinzug getrennt. Das Portal soll den Antrag
(auch von Menschen ohne Zugang), die Entscheidung der Vereinsleitung, den Austritt nach den Kündigungsregeln sowie
Tarife und SEPA-Mandate an einem Ort führen. Den Beitragseinzug selbst macht der Verein weiter außerhalb; das Portal
liefert dafür einen Export.

## Begriffe

- **Mitgliedsantrag** – Antrag auf Mitgliedschaft im Verein und/oder in Abteilungen, für eine Person.
- **Antragsformular** – öffentliche Seite „Mitglied werden“ (Link/QR-Code) bzw. die Seite unter „Ich“.
- **Annehmen / Ablehnen** – Entscheidung der Vereinsleitung über den Antrag (je Mitgliedschaft).
- **Austritt erklären** – Kündigung durch das Mitglied bzw. seinen Vertreter; wirkt sofort nach den
  **Kündigungsregeln** (Frist, Termin, Hinweistext).
- **Tarif** – Vereinstarif oder Abteilungstarif mit Betrag und Zahlungsrhythmus.
- **SEPA-Mandat** (kurz Mandat) – Lastschriftmandat mit Kontoinhaber, IBAN, ggf. BIC, Mandatsreferenz, Datum.
- **Gläubiger-ID** – Gläubiger-Identifikationsnummer des Vereins (Vereinseinstellung).

## Ziele

1. **Antrag stellen**
   - Öffentliches Antragsformular „Mitglied werden“, erreichbar über einen Link des Vereins (ohne Anmeldung).
   - Unter „Ich“: Antrag für sich, für vertretene Personen oder für eine weitere Abteilung.
   - Abgefragt: Vorname, Nachname, Geburtsdatum, Geschlecht (optional), Adresse, E-Mail, Telefon (optional),
     gewünschte Mitgliedschaften (Verein und/oder Abteilungen) mit je einem Tarif, Einwilligungen (die für neue
     Mitglieder vorgesehenen Vorlagen aus `compliance`), SEPA-Mandat, Bestätigung der Kündigungsregeln und der
     Datenschutzerklärung des Vereins.
   - Bei Minderjährigen zusätzlich eine erziehungsberechtigte Person (Name, E-Mail, Telefon); deren E-Mail ist die
     Kontaktadresse, Einwilligungen und Mandat gibt sie ab.
   - Eine Abteilungsmitgliedschaft setzt die Vereinsmitgliedschaft voraus (bestehend oder im selben Antrag).
   - Öffentliches Formular: Der Antrag gilt erst nach Bestätigung der E-Mail-Adresse über einen Link als gestellt.
2. **Entscheiden** (nur Vereinsleiter; Vereinsadministratoren sehen Anträge, entscheiden nie – ADR 0006)
   - Anträge erscheinen in „Zu tun“ der Vereinsleiter.
   - Je beantragter Mitgliedschaft annehmen (mit Eintrittsdatum, Tarif änderbar) oder ablehnen (mit Begründung).
   - Vor dem Annehmen zeigt das Portal mögliche Doppelungen (gleicher Name und Geburtsdatum, gleiche E-Mail, auch
     Gäste); die Vereinsleitung wählt „neue Person“ oder „mit vorhandener Person zusammenführen“.
   - Nach dem Annehmen: Person angelegt bzw. ergänzt, Mitgliedschaften über `people.services.join_club` /
     `join_department`, bei Minderjährigen die erziehungsberechtigte Person (ohne Mitgliedschaft) samt Vertretung,
     Einwilligungen als Einträge, Mandat gespeichert, Einladung per Mail (Person bzw. erziehungsberechtigte Person).
   - Die Antragsteller bekommen das Ergebnis per Mail (bzw. Benachrichtigung, wenn sie einen Zugang haben); die
     Abteilungsleitung erfährt von neuen Mitgliedern ihrer Abteilung (Benachrichtigung).
3. **Austritt**
   - Unter „Ich“: „Austritt erklären“ für den Verein oder einzelne Abteilungen, auch für vertretene Personen.
   - Das Portal zeigt vorher das Austrittsdatum nach den Kündigungsregeln und wendet es ohne Freigabe an
     (`leave_club` / `leave_department`); Austritt aus dem Verein beendet alle Abteilungsmitgliedschaften zum selben
     Datum. Eingangsbestätigung per Mail.
   - Die Vereinsleitung sieht neue Austritte zur Kenntnis in „Zu tun“, kann das Datum korrigieren und Austritte selbst
     eintragen (z. B. schriftlich eingegangen).
   - Ein erklärter Austritt lässt sich bis zum Austrittsdatum durch die Vereinsleitung zurücknehmen.
4. **Kündigungsregeln** (pflegt die Vereinsleitung)
   - Für den Verein; für einzelne Abteilungen optional abweichend.
   - Frist in Monaten (0–24), Termin (Monats-, Quartals-, Halbjahres- oder Jahresende) und Hinweistext.
   - Austrittsdatum = letzter Tag des Termins, der nach Zugang plus Frist frühestens erreicht wird.
5. **Tarife** (pflegt die Vereinsleitung)
   - Vereinstarife und Tarife je Abteilung: Name, Betrag, Zahlungsrhythmus (jährlich, halbjährlich, vierteljährlich,
     monatlich), optional Altersgrenze („bis einschließlich N Jahre“ bzw. „ab N Jahre“), aktiv ja/nein.
   - Jede Mitgliedschaft hat höchstens einen Tarif; die Vereinsleitung ändert ihn jederzeit (protokolliert).
   - Wird jemand volljährig oder passt die Altersgrenze nicht mehr, erscheint bei der Vereinsleitung „Tarif prüfen“ in
     „Zu tun“.
6. **SEPA-Mandat**
   - Felder: Kontoinhaber, IBAN (Prüfziffer geprüft), BIC (optional), Mandatsreferenz (vom Portal vergeben, nie neu
     vergeben), Datum der Erteilung, Art (Antrag, „Meine Daten“, auf Papier erfasst), widerrufen/beendet am.
   - Mandatstext: Vorlage mit Gläubiger-ID, Vereinsname und Mandatsreferenz; Standardtext für SEPA-Basislastschrift,
     von der Vereinsleitung anpassbar. Der erteilte Text wird als Schnappschuss beim Mandat gespeichert.
   - Unter „Meine Daten“: neue Bankverbindung angeben → neues Mandat, das alte endet; Hinweis an die Vereinsleitung.
   - Vereinsleitung erfasst Mandate von Papier (Bestandsmitglieder).
   - Ein Mandat gilt für alle Mitgliedschaften der Person; mit dem Austritt aus dem Verein endet es.
7. **Export** (nur Vereinsleiter)
   - Excel/CSV: Mitglieder mit Mitgliedschaften, Eintritt/Austritt, Tarif, Betrag, Rhythmus, Kontoinhaber, IBAN, BIC,
     Mandatsreferenz, Mandatsdatum, Gläubiger-ID. Filter: Stichtag, nur mit Mandat. Export im Protokoll.

## Rechte

- Anträge entscheiden, Austritte korrigieren/zurücknehmen/eintragen, Tarife, Kündigungsregeln, Mandatstext,
  Gläubiger-ID pflegen, Mandate auf Papier erfassen, Bankdaten vollständig sehen, Export: **nur Vereinsleiter**.
- Vereinsadministratoren: Anträge und Austritte sehen, nichts entscheiden; IBAN nur maskiert.
- Abteilungsleitung und -administration: keine Anträge, keine Bankdaten; sehen Tarif der Abteilungsmitgliedschaft in
  der Personenansicht (Call des Entwurfs).
- Mitglied bzw. Vertreter: eigene Anträge und deren Stand, Austritt erklären, Bankverbindung ändern, IBAN nur maskiert
  (letzte vier Stellen).
- Prüfung in `portal/membership/rights.py` auf Basis von `people.rights`; 404 außerhalb der Sicht, 403 sichtbar ohne
  Recht.

## Datenschutz und Sicherheit

- IBAN und Kontoinhaber verschlüsselt gespeichert (wie das Mail-Passwort, `club.models._fernet` bzw. gemeinsamer
  Helfer); in der technischen Verwaltung nur maskiert/als `secret_fields`.
- Jeder Abruf der vollständigen IBAN (Ansicht, Export) wird mit `audit.log` protokolliert.
- Öffentliches Formular: E-Mail-Bestätigung, Begrenzung je IP-Hash und Zeitraum (Muster `GuestSignupLog`),
  Honeypot-Feld, keine Auskunft darüber, ob eine Person schon existiert.
- Unbestätigte Anträge werden nach 7 Tagen gelöscht, abgelehnte nach 3 Monaten, angenommene nach dem Annehmen auf die
  Entscheidung reduziert (Daten liegen dann bei der Person) – *Calls des Entwurfs*.
- Auskunft: Anträge, Austrittserklärungen, Tarife, Mandate (IBAN maskiert in der Auskunft? – nein: die eigene
  vollständige IBAN gehört in die Auskunft).
- Löschen: Anträge, Mandate, Tarifzuordnungen mit der Person. Ein Mandat hält die Löschung bis 14 Monate nach dem
  Ende des Mandats auf (Aufbewahrung nach SEPA-Regeln) – *Call des Entwurfs*, Grund in `lifecycle.py` bzw.
  Löschsperre.

## Calls aus der Prüfung des Entwurfs

- **Einwilligungen im Antrag:** alle aktiven Einwilligungs-Vorlagen des Vereins mit Zielgruppe „Vereinsmitglieder“
  und der gewählten Abteilungen mit Zielgruppe „Abteilungsmitglieder“; Erklärungen werden im Antrag nicht abgefragt.
  Keine Änderung an `compliance`.
- **Antragsformular ein- und ausschalten:** Vereinseinstellung „Mitgliedsanträge annehmen“, nach dem Update aus.
  Einschalten geht erst, wenn Gläubiger-ID, mindestens ein aktiver Vereinstarif, die Kündigungsregel des Vereins und die
  Datenschutzerklärung (URL)
  gepflegt sind. Angeboten werden aktive Abteilungen mit mindestens einem aktiven Tarif und aktive Tarife.
- **Zusammenführen mit einer vorhandenen Person:** Die Vereinsleitung wählt je Feld, ob der gespeicherte Wert bleibt
  (Vorgabe) oder der aus dem Antrag übernommen wird; leere Felder werden gefüllt. Ist die Person ein Gast, endet die
  Rolle „Gast“ mit dem Eintritt (Änderung über `events.guests`, neuer Service dort). Auch die erziehungsberechtigte
  Person wird auf Doppelungen geprüft; existiert sie schon (mit oder ohne Benutzer), wird nur die Vertretung angelegt.
- **Austritt zurücknehmen:** stellt die Vereinsmitgliedschaft und genau die Abteilungsmitgliedschaften wieder her,
  die durch diesen Austritt beendet wurden (gleiches Datum, im Austritt vermerkt); ein durch den Austritt beendetes
  Mandat lebt wieder auf. Neue Services in `people.services` für Zurücknehmen und Datum ändern (protokolliert).

## Entschieden nach der Prüfung des Entwurfs

- **Minderjährige:** Bei Minderjährigen handeln nur ihre Vertreter (Antrag unter „Ich“, Austritt erklären,
  Bankverbindung ändern); die Minderjährigen sehen ihre Mitgliedschaft, Tarif und Mandat (maskiert) nur. Volljährige
  handeln selbst, ihre Vertreter dürfen es ebenfalls.
- **Schlüssel der Bankdaten:** Verschlüsselung mit dem Geheimschlüssel des Portals (wie das SMTP-Passwort, ADR 0019).
  `docs/betrieb.md` und die Backup-Seite weisen deutlich darauf hin, den Geheimschlüssel zu exportieren und mit der
  Sicherung aufzubewahren, weil sonst alle Bankdaten unlesbar sind. Kein eigener Schlüssel.
- **Stichtag der Altersgrenze:** Vereinseinstellung „Alter für Tarife“: „Jahrgang“ (laufendes Jahr minus Geburtsjahr, also
  das Alter, das die Person im laufenden Jahr erreicht; Vorgabe) oder „Geburtsdatum“ (genaues Alter). „Tarif prüfen“ erscheint bei „Jahrgang“ zum 1. Januar, bei
  „Geburtsdatum“ am Tag, an dem die Altersgrenze über- oder unterschritten wird.

## Nicht-Ziele

- Kein Beitragseinzug, keine Beitragsberechnung, keine Lastschriftdatei (pain.008), keine Rücklastschriften, keine
  Beitragsrechnungen.
- Keine neue Rolle „Kassenwart“.
- Keine Online-Signatur des Mandats (Zustimmung per Häkchen und Schnappschuss des Texts).
- Keine Freigabe durch Abteilungsleitungen.
- Keine Selbstregistrierung eines Zugangs: Der Zugang entsteht erst mit der Annahme per Einladung.

## Anti-Ziele

- Bankdaten dürfen nirgends im Klartext außerhalb der berechtigten Ansicht und des Exports erscheinen (nicht in
  Mails, Benachrichtigungen, Protokolltexten, Auskunft fremder Personen, technischer Verwaltung).
- Das öffentliche Formular darf nicht verraten, wer Mitglied ist.

## Ansätze

- **Eigene App `portal.membership` (gewählt, Call):** Anträge, Austritte, Kündigungsregeln, Tarife, Mandate; legt
  Personen und Mitgliedschaften über `people.services` an; Anbindung an Menü, „Zu tun“, Benachrichtigungen,
  Auskunft/Löschen über Registrierungen. Bankdaten getrennt vom Rest.
- **Ausbau von `portal.people`:** weniger neue Struktur, aber die ohnehin große App würde Bankdaten und Antragslogik
  aufnehmen. Verworfen.

## Entschieden vom Maintainer

- Anträge für Verein und Abteilungen, auch von Menschen ohne Zugang (öffentliches Formular, Variante B).
- Alle Eintritte gibt die Vereinsleitung frei, auch in Abteilungen.
- Austritt wirkt sofort nach den Kündigungsregeln; Kündigungsregeln konfigurierbar.
- SEPA-Mandat im Antrag; Mitglieder- und Abteilungstarife pflegbar.
- Tarif und Mandat nur erfassen und exportieren (Variante A).
- Keine neue Rolle; Vereinsleiter sehen die Bankdaten.

## Oberfläche (Vorschlag)

- Öffentlich: „Mitglied werden“ (mehrstufig: Person → Mitgliedschaften und Tarife → Einwilligungen → SEPA-Mandat →
  Zusammenfassung), Bestätigungsseite, Seite nach der E-Mail-Bestätigung.
- „Ich“: „Mitgliedschaft“ mit eigenen und Familienmitgliedschaften, Tarif, Mandat (maskiert), „Austritt erklären“,
  „Mitgliedschaft beantragen“, Stand offener Anträge.
- „Verein“: „Mitgliedschaft“ mit Reitern „Anträge“, „Austritte“, „Tarife“, „Kündigungsregeln“, „SEPA“ (Gläubiger-ID,
  Mandatstext, Export); Link zum Antragsformular mit QR-Code.
- Personenseite: Tarif je Mitgliedschaft, Mandat (maskiert bzw. für Vereinsleiter mit „IBAN anzeigen“).

## Rahmen

- App `portal.membership` mit `models.py`, `services.py`, `rights.py`, `menu.py`, Admin über `PortalAdmin`.
- `compliance` wird von `membership` importiert (Einwilligungen); keine bestehende App importiert `membership`
  außer `privacy`.
- Hilfe: neues Kapitel „Mitgliedschaft“, Ergänzungen „Datenschutz“, „Für den Verein“, „Meine Daten“; ADR 0022;
  Demodaten; E2E mit axe für alle neuen Seiten; vereinsneutral.

## Dem Umsetzenden überlassen

Datenmodell im Einzelnen, Format der Mandatsreferenz, Aufteilung der Formularschritte, Wortlaut der Mails,
Exportspalten-Reihenfolge, Reihenfolge der Aufgaben.
