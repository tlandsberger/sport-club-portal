# 0007 – Einrichtung und Mail-Versand im Portal

- Status: angenommen
- Datum: 2026-12-21
- Ersetzt teilweise: [0001](0001-technische-grundlagen.md) und [0002](0002-personen-und-rollen.md) (erster Zugang und
  Mail-Konfiguration)

## Kontext

Bisher brauchte das Portal beim ersten Start zwei Dinge aus der Betriebskonfiguration: `PORTAL_INITIAL_ADMIN_EMAIL`
lud den ersten Vereinsadministrator per Mail ein, und die SMTP-Daten standen in `PORTAL_EMAIL_*`. Das hat Nachteile:

- Die Einladung geht nur raus, wenn der Mail-Versand schon funktioniert. Fehlt er, hilft nur der Link im Log.
- Wer den Betrieb einrichtet, muss SMTP-Zugangsdaten als Umgebungsvariablen pflegen. Eine Änderung braucht einen
  Neustart des Stacks, und der Verein kann sie nicht selbst vornehmen.
- Der Verein stellt sonst alles im Portal ein (Name, Farben, Kontakt). Der Mail-Versand fiel aus diesem Bild.

## Entscheidung

### Einrichtung mit Code aus dem Log

- **Solange es keinen Benutzer gibt**, zeigt das Portal eine Einrichtungsseite („Portal einrichten“). Sie verlangt einen
  **Einrichtungscode**, der nur im Container-Log steht. Wer das Log lesen darf, darf das Portal einrichten.
- Der Entrypoint erzeugt den Code mit `manage.py setup_code`. Fehlt er (Start ohne den Befehl), erzeugt ihn der erste
  Aufruf der Seite. Jeder Neustart erzeugt einen neuen Code und macht den alten ungültig.
- **Code:** 12 Zeichen im Format `XXXX-XXXX-XXXX` aus einem Alphabet ohne verwechselbare Zeichen. Er liegt nur als
  SHA-256 in der Datenbank. Groß-/Kleinschreibung, Leerzeichen und Bindestriche spielen bei der Eingabe keine Rolle.
- **Fehlversuche:** Nach 5 Fehlversuchen ist die Eingabe 15 Minuten für alle gesperrt. Wer die Einrichtung so
  blockiert, wird durch einen Neustart des Containers umgangen: Der neue Code hat keine Sperre.
- **Ablauf:** Code eingeben, dann Name und Kurzname des Vereins sowie Vorname, Nachname und E-Mail-Adresse der eigenen
  Person. Das Portal legt die Person mit der Rolle Vereinsadministrator und den Benutzer an und öffnet die
  Einrichtungs-Sitzung der Einladungen. Dort richtet die Person Passkey oder Passwort ein; danach führt „Weiter“ zu
  „E-Mail-Versand“. Auf der Seite zum Einrichten der Anmeldung steht im Einrichtungsmodus ein Hinweis, dass der
  Mail-Versand noch fehlt und eine Anmeldung per Code deshalb nicht geht.
- **Ende:** Mit dem ersten Benutzer ist die Seite 404 und der Code ungültig (`needs_setup` ist „kein Benutzer“). Der
  Abschluss verbraucht den Code mit einem einzigen Löschen; bei zwei gleichzeitigen Abschlüssen wird nur einer
  Vereinsadministrator, der andere bekommt einen Hinweis. Die Einrichtung steht im Änderungsprotokoll.
- **Rettung:** Schließt der erste Vereinsadministrator die Einrichtung ab, ohne Passkey oder Passwort anzulegen (Browser
  zu, mehr als 30 Minuten), gibt es einen Benutzer ohne Anmeldeweg und die Einrichtungsseite ist weg. Dann hilft:
  `docker exec <container> python manage.py invite <mail> --admin --no-mail`. Der Link steht in der Ausgabe.

### Mail-Versand als Vereinseinstellung

- **`MailSettings`** (`portal.club`) ist ein Singleton mit Server, Port, Verschlüsselung (STARTTLS, SSL/TLS, Keine),
  Benutzername, Passwort und Absenderadresse. Die Seite „Verein“ → „E-Mail-Versand“ zeigt sie nur Vereinsadministratoren;
  für alle anderen ist sie 403 wie das Erscheinungsbild.
- **Passwort:** mit Fernet verschlüsselt gespeichert, der Schlüssel wird aus `PORTAL_SECRET_KEY` abgeleitet. Es wird nie
  angezeigt; ein leeres Feld behält das bisherige. Das Änderungsprotokoll nennt es nur als „geändert“. **Folge:** Wechselt
  `PORTAL_SECRET_KEY`, lässt sich das Passwort nicht mehr lesen. Es gibt keinen Absturz, aber auch keinen Versand, bis
  ein Vereinsadministrator das Passwort neu eingibt.
- **„Testmail senden“** schickt an die Adresse des angemeldeten Vereinsadministrators und zeigt die Fehlermeldung des
  Servers an.
- **Eigenes Backend** `portal.club.mail.PortalEmailBackend` (Django `MAILERS`) entscheidet bei jedem Versand, in dieser
  Reihenfolge:
  1. `PORTAL_TEST_MAIL_DIR` gesetzt: Mails als Dateien, die Vereinseinstellung gilt nicht (nur für Tests und E2E; das
     Verzeichnis muss für das Portal beschreibbar sein; Django legt es an, wenn der übergeordnete Ordner beschreibbar
     ist).
  2. Vereinseinstellung vollständig (Server, Absenderadresse, lesbares Passwort): SMTP.
  3. `PORTAL_DEBUG`: Konsole.
  4. Sonst: nicht senden, Hinweis im Log.
- **Fehler im Alltag:** Das Backend wirft bei Transportfehlern nie. Der Fehler steht im Log, ein Request oder eine
  Schleife über Empfänger bricht nicht ab, und die Push-Benachrichtigung bleibt unberührt. Nur die Testmail sieht den
  Fehler.
- **Hinweis:** Ist der Mail-Versand nicht eingerichtet, sehen Vereinsadministratoren auf der Startseite einen Hinweis.
- **Absendername:** Ohne Eintrag unter „Verein“ → „Allgemein“ gilt der Vereinsname.

### Entfällt ersatzlos

`PORTAL_INITIAL_ADMIN_EMAIL`, `PORTAL_EMAIL_HOST`, `PORTAL_EMAIL_PORT`, `PORTAL_EMAIL_USER`, `PORTAL_EMAIL_PASSWORD`,
`PORTAL_EMAIL_USE_TLS`, `PORTAL_EMAIL_FROM`, `PORTAL_EMAIL_FILE_PATH` sowie der Befehl `bootstrap_admin`. Neu ist nur
`PORTAL_TEST_MAIL_DIR` für Tests. `seed_demo` setzt eine Einrichtung voraus; ein Vereinsadministrator darf schon
existieren.

## Konsequenzen

- ➕ Der Betrieb braucht für den Start nur Schlüssel, Adresse und Volume. SMTP-Daten pflegt der Verein selbst.
- ➕ Die Einrichtung klappt auch ohne funktionierenden Mail-Versand.
- ➕ Das Passwort steht nirgends im Klartext (weder in der Konfiguration noch im Protokoll).
- ➖ Wer das Container-Log lesen kann, kann das Portal einrichten, solange es leer ist. Der Code ist kurzlebig, die
  Fehlversuche sind begrenzt.
- ➖ `PORTAL_SECRET_KEY` ist jetzt auch Teil der Wiederherstellung: Ohne ihn muss das Mail-Passwort neu eingegeben werden.
- ➖ Ein Benutzer ohne Anmeldeweg nach abgebrochener Einrichtung braucht den Rettungsbefehl.
- ➖ Wer die Einrichtung durch Fehlversuche sperrt, hält sie bis zum Ablauf der Sperre oder einem Neustart auf.

## Verworfene Alternativen

- **Zeitfenster ohne Code:** Wer nach dem Start zuerst die Seite aufruft, würde Vereinsadministrator.
- **Nur ein Befehl ohne Oberfläche:** Der Betreiber müsste Name, Person und Zugang per Kommandozeile anlegen.
- **Einladung per Umgebungsvariable beibehalten:** braucht funktionierenden Mail-Versand oder den Link aus dem Log.
- **Mail-Konfiguration weiter in `PORTAL_EMAIL_*`:** der Verein könnte sie nicht selbst ändern.
