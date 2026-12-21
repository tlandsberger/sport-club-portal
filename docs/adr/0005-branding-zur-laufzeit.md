# 0005 – Branding zur Laufzeit

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Das Portal soll für jeden Verein nur über Einstellungen im Portal passen: Name, Logos, App-Icon, Farben, Piktogramme und
Texte. Abteilungen sollen optional ein eigenes Erscheinungsbild haben. Gleichzeitig gelten die Regeln des Projekts:
Tailwind baut die Klassen zur Build-Zeit, die CSP erlaubt keine Inline-Skripte und -Styles, es gibt keine externen
Quellen, und beide Themes müssen WCAG AA erfüllen.

## Entscheidung

### Farben als CSS-Datei je Bereich

- Tailwind und DaisyUI bleiben unverändert (Themes `portal-light`/`portal-dark` mit neutralen Standardfarben). Die
  **Werte der DaisyUI-Farbrollen** liefert das Portal zur Laufzeit als eigene CSS-Datei: `/branding/verein.css` und
  `/branding/abteilung/<id>.css`. Die Dateien setzen nur die Variablen der Farbrollen (`--color-<rolle>`), so bleibt die
  CSP ohne Inline-Styles.
- Die **Datei des Vereins** gilt auf jeder Seite. Eine **Seite mit Abteilungsbezug** bindet zusätzlich die Datei der
  Abteilung ein; sie überschreibt die Variablen nur in einem Container `.brand-dept-<id>`, damit Navigation und
  Kopfzeile im Vereinsbranding bleiben.
- **Caching:** Alle Branding-URLs tragen `?v=<Club.branding_version>`. Jede Änderung erhöht die Version
  (`branding.bump_version`). Mit aktueller Version darf der Browser ein Jahr cachen (`immutable`), mit alter Version
  fragt er immer nach.
- **Schriftfarben** auf `primary`, `secondary`, `accent` und `neutral` berechnet das Portal (Schwarz oder Weiß, nach
  Kontrast). Der Verein stellt sie nicht ein.
- **Kontrast:** Das Portal prüft die Schrift (`base-content`) auf der Fläche (`base-100`) nach WCAG (mindestens
  4,5:1) und warnt im Formular. Die vier Farbrollen brauchen keine Prüfung: Schwarz oder Weiß erreicht auf jeder Farbe
  mindestens 4,5:1. Die Warnung verhindert das Speichern nicht. Der Verein ist für beide Themes selbst verantwortlich.
- **Piktogramme** zeigt das Portal als CSS-Maske (`.pikto-<id>`) in der Schriftfarbe auf einem Kreis in der Leitfarbe; die
  Regeln stehen in der Datei des Vereins.

### Hochgeladene Bilder: nur Raster, neu kodiert

- Angenommen werden nur **PNG, JPEG und WebP** bis 5 MB und 16 Megapixel. Pillow öffnet und dekodiert das Bild, das Portal
  speichert es **neu als PNG** (höchstens 1024 Pixel Kantenlänge, Drehung aus den EXIF-Daten angewendet, Metadaten und
  alles, was kein Bild ist, entfallen). **SVG wird nicht angenommen.** Der Entwurf empfahl „SVG nur bereinigt“; Neukodieren
  ist sicherer als Bereinigen und braucht keine Bibliothek für SVG.
- **Favicon und App-Icons** (32, 180, 192, 512 Pixel und die maskierbare Variante) erzeugt der Server beim Hochladen des
  App-Icons und liefert sie unter `/branding/icons/<name>`. Das Manifest und das Favicon zeigen darauf.
- Dateien liegen unter `PORTAL_DATA_DIR/uploads/`. Es gibt keine öffentliche Medien-URL; ausgeliefert wird über Views.
  Branding-Dateien (Logos, Icons, Piktogramme, CSS) sind ohne Anmeldung abrufbar, weil die Anmeldeseite sie braucht.

### Verein und Abteilung

- **Verein:** Name, Kurzname, Logo (hell, optional dunkel), App-Icon, Farben je Theme, Piktogramme und Texte
  (Willkommenstext, Kontakt-E-Mail, Ort, Website, Links auf Datenschutzerklärung und Impressum, Absendername und
  Fußzeile der E-Mails). Änderungen am Branding und an den Texten protokolliert das Portal.
- **Abteilung:** Anzeigename, Logos, Piktogramm und Farben. Was sie nicht einstellt, übernimmt sie vom Verein.
- **Anzeigename:** Ohne Anzeigenamen heißt die Abteilung „{Verein} – {Abteilung}“, damit der Abteilungsbezug sichtbar
  bleibt; der Name des Vereins allein käme nur bei einer Seite ohne Abteilung vor.
- **Wo es gilt:** Auf allem, was zur Abteilung gehört: Seiten und Verwaltungsseiten der Abteilung, Mails und
  Push-Benachrichtigungen dazu (die späteren Fachbereiche ab Etappe 2 und das Abrechnungs-PDF in Etappe 3).
  **Navigation, Startseite, Anmeldung, App-Icon und Favicon bleiben immer im Vereinsbranding.**
- **Schalter „Abteilungen dürfen ein eigenes Erscheinungsbild verwenden“** (`Club.allow_department_branding`): Ist er
  aus, liefert die Datei der Abteilung nur einen Kommentar, das Logo fällt auf das des Vereins zurück und überall gilt
  das Vereinsbranding. Die Einstellungen der Abteilungen bleiben gespeichert.
- **Rechte und Wirkung getrennt:** `rights.can_edit_branding` ignoriert den Schalter, die Abteilung kann ihre
  Einstellungen also weiter pflegen. Die Wirkung des Schalters setzen `branding.effective` und die CSS-View um.
  Abteilungsadministratoren ändern das Erscheinungsbild ihrer Abteilung, nur der Vereinsadministrator das des Vereins
  und die Piktogramme.

### Logo auf der Neutralfarbe

Seitenleiste, Kopfzeile und Anmeldeseite stehen auf der Neutralfarbe. Ein helles Logo ist auf einer dunklen
Neutralfarbe unlesbar. Deshalb wählt das Portal das Logo je Theme nach der Helligkeit der Neutralfarbe: Ist sie dunkel
(weiße Schrift), kommt das Logo für dunkle Flächen, sonst das für helle. Fehlt das passende, nimmt das Portal das andere.

### Texte

Die Begriffe der Oberfläche („Übungsleiter“, „Abteilung“ …) bleiben fest im Code und in den Übersetzungen. Nur die Texte
des Vereins sind konfigurierbar. Der Name des Portals in der Oberfläche ist der Vereinsname.

## Konsequenzen

- ➕ Ein neuer Verein braucht keinen Code und kein CSS, nur Einstellungen.
- ➕ Die CSP bleibt streng; Farben und Bilder kommen aus eigenen Dateien.
- ➕ Hochgeladene Bilder können kein Skript einschleusen.
- ➖ Kein SVG: Logos mit feinen Linien müssen als Raster in ausreichender Auflösung hochgeladen werden (bis 1024 Pixel).
- ➖ Farben müssen beide Themes bedienen; die Kontrastwarnung ist nur ein Hinweis.
- ➖ Jede Seite lädt zusätzlich eine kleine CSS-Datei (und bei Abteilungsbezug eine zweite).
- ➖ Eine Abteilung ohne eigenes Logo zeigt das des Vereins; das gewünschte Logo „ohne Verein“ gibt es nicht.

## Verworfene Alternativen

- **Farben als Inline-Styles oder `<style>` in der Seite:** verletzt die CSP.
- **Tailwind-Klassen zur Laufzeit bauen:** braucht den Build im Container; DaisyUI-Variablen genügen.
- **SVG bereinigt zulassen:** Das Bereinigen ist fehleranfälliger als das Neukodieren eines Rasterbildes.
- **Branding der Abteilung überall:** Dann wechselt die Oberfläche einer Person in mehreren Abteilungen bei jedem Klick ihr
  Aussehen.
- **Schalter und Rechte verknüpfen:** Dann könnte eine Abteilung ihre Einstellungen nach dem Abschalten nicht mehr sehen
  oder ändern und sie gingen verloren.
